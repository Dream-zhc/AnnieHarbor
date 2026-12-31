"""Public keyboard turns. The writer owns the words, Realtime keeps the conversation."""

import asyncio
import time
from contextlib import aclosing

from annie_brain.context import select_restorable_context
from annie_brain.mind_reply import keyboard_messages
from annie_brain.persona import writer_persona_voice

FIRST_TOKEN_SECONDS = 2.5
RECALL_BUDGET_SECONDS = 0.06


async def _recall_memory(client, user, owned):
    """Share the exact same canonical MemoryStore (bootstrap + local BM25 recall + recap) as Realtime."""
    now = time.time_ns() // 1_000_000
    if client._memory_expires_at_ms is not None and now >= client._memory_expires_at_ms:
        client.memory_changed()
    bootstrap = (client._memory_bootstrap or "").strip()
    recall_hint = (client._memory_recall or "").strip()
    recall_ms = None
    if client.memory is not None and hasattr(client.memory, "recall_hint") and user.strip():
        revision = client._memory_revision
        previous = (f"{client._recall_said} {client._last_reply_text}".strip()
                    if client._recall_said else "")
        started = time.perf_counter()
        try:
            async with asyncio.timeout(RECALL_BUDGET_SECONDS):
                hint = await client.memory.recall_hint(
                    client.robot.config.robot_id, client.robot.persona_id, user, previous)
            recall_ms = round((time.perf_counter() - started) * 1000, 2)
            if owned() and revision == client._memory_revision:
                recall_hint = (hint or "").strip()
                client._recall_said = user.strip()
                if hint != client._memory_recall:
                    client._memory_recall = hint
                    client.visual_changed()
                    if hint:
                        client.publish("memory.recalled", chars=len(hint), source="text_chat")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            recall_ms = round((time.perf_counter() - started) * 1000, 2)
            if owned():
                client.publish("memory.recall.failed", reason=type(exc).__name__, source="text_chat")
    recap = (client._recap_hint() or "").strip()
    # Put per-turn BM25 recall first so specific relevant memories are never clipped by bootstrap.
    parts = [part for part in (recall_hint, bootstrap, recap) if part]
    return "\n".join(parts), recall_ms


async def _prompt(client, user, owned):
    from annie_runtime.realtime import IDLE_SESSION_GAP_SECONDS

    now_ms = time.time_ns() // 1_000_000
    profile = client.active_persona_profile() or {}
    social = {key: value for key, value in client.social_state.items()
              if value.get("generation", client.robot.generation) == client.robot.generation}
    voice = writer_persona_voice(
        profile, persona_id=client.robot.persona_id,
        display_name=client._persona_display_name, self_notes=client.self_notes,
        social=social, now_ms=now_ms,
    )
    rows = client.robot.recent_context()
    packet = select_restorable_context(
        [row for row in rows if not row.get("private_memory")],
        speech_enabled=True, max_turns=min(8, client.history_turns, client.robot.context_limit),
        char_budget=client.restore_char_budget, now_ms=now_ms,
        stale_after_ms=IDLE_SESSION_GAP_SECONDS * 1000)
    memory, recall_ms = await _recall_memory(client, user, owned)
    inner = (client.inner_life.hint(client.robot.config.robot_id, brief=True, keyboard=True)
             if client.inner_life else "")
    visual_parts = [part for part in (client._fresh_visual(), client._fresh_view_hint()) if part]
    speaker = client.speakers.instruction_hint() if client.speakers is not None else ""
    data = keyboard_messages(
        voice, user, packet["turns"], visual="\n".join(visual_parts),
        inner=inner, memory=memory, language=client.language.instruction_hint(),
        clock=client._clock_text or "", speaker=speaker,
    )
    return data, len(memory), recall_ms



async def _item(socket, role, text):
    kind = "input_text" if role == "user" else "output_text"
    await socket.send({"type": "conversation.item.create", "item": {
        "type": "message", "role": role, "content": [{"type": kind, "text": text}]}})


async def write_text(c, turn_id, user, socket, identity):
    """One accepted public turn, including any pre-output handoff, has exactly one ledger row."""
    def owned():
        return (c._text_job is asyncio.current_task() and c.turn_id == turn_id and not c._stopping
                and c.ready and not c.speech_active and c.socket is socket
                and c.robot.session_state() == identity and c.turn_identity == identity)

    async def handoff(reason):
        if not owned():
            return
        c._writer_fallback = True
        c.publish("text_writer.fallback", turn_id=turn_id, model=c.model, reason=reason)
        await c._send_instruction_update(socket, c.robot.generation)
        if not owned():
            return
        async with asyncio.timeout(2):
            await _item(socket, "user", user)
            if not owned():
                return
            c.publish("llm.request_started", turn_id=turn_id, model=c.model)
            await socket.send({"type": "response.create", "response": {"modalities": ["text"]}})
        if owned():
            c._text_job = None  # the socket reader now owns this turn

    try:
        if not owned():
            return
        data, memory_chars, recall_ms = await _prompt(c, user, owned)
        if not owned():
            return
        c.publish("llm.request_started", turn_id=turn_id, model=c.text_writer.model, thinking=False,
                  **({"memory_chars": memory_chars} if memory_chars else {}),
                  **({"recall_ms": recall_ms} if recall_ms is not None else {}))
        raw = []
        async with aclosing(c.text_writer.stream(data)) as stream:
            try:
                async with asyncio.timeout(FIRST_TOKEN_SECONDS):
                    first = await anext(stream)
            except Exception as exc:
                # The adapter filters empty deltas and thinking. Never retry a partial answer.
                await handoff(type(exc).__name__)
                return
            if not owned():
                return
            raw.append(first)
            await c._reply_delta(first)
            async for part in stream:
                if not owned():
                    return
                raw.append(part)
                await c._reply_delta(part)
        if not owned():
            return
        await c._reply_text_done("".join(raw))
        if not owned():
            return
        if not c.text.strip():
            await c._finish_reply("failed", "empty_text")
            return
        # Exactly the pair visible to the workbench. Never replay a hidden prompt,
        # a cancelled draft, a sensor event or a response.create for this pair.
        async with asyncio.timeout(2):
            await _item(socket, "user", user)
            if not owned():
                return
            await _item(socket, "assistant", c.text)
        if not owned():
            return
        c.publish("text_writer.synced", turn_id=turn_id, model=c.text_writer.model)
        await c._finish_reply("completed")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        if owned():
            c.publish("text_writer.failed", turn_id=turn_id, reason=type(exc).__name__)
            await c._finish_reply("failed", "text_writer_failed")
    finally:
        if c._text_job is asyncio.current_task() and c.turn_id == turn_id:
            c._finish("cancelled", cancel_source="text_writer_preempted")
