"""The keyboard writer runs inside the workbench turn, including real ledger and cancellation."""

import asyncio
import tomllib
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from annie_core import RobotConfig, RobotUnavailableError
from annie_runtime import HarborRuntime, text_chat
from annie_runtime.__main__ import dialogue_profiles, text_writer_factory

from tests.test_async_mind import Writer
from tests.test_phase5 import FakeSocket, row
from tests.test_phase7_runtime import ready

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def project(tmp_path, writer):
    rt = HarborRuntime(
        [RobotConfig("a", room_id="roomv2")], tmp_path / "test.db",
        realtime_key="offline", realtime_socket_factory=FakeSocket, inner_life_enabled=True,
        persona_profiles=dialogue_profiles(ROOT, {"ANNIE_TEXT_CHAT": "qwen4"}),
        text_writer_factory=lambda: writer,
    )
    await ready(rt)
    try:
        yield rt, rt.realtime["a"]
    finally:
        await rt.close()
        assert writer.closed


def sent(c, kind):
    return [event for event in c.socket.outbound if event["type"] == kind]


def test_opt_in_and_voice_separation():
    llm = tomllib.loads((ROOT / "config/providers.toml").read_text())["llm"]
    assert text_writer_factory(llm, {}) is None
    with pytest.raises(ValueError):
        text_writer_factory(llm, {"ANNIE_TEXT_CHAT": "oops"})
    with pytest.raises(ValueError):
        text_writer_factory(llm, {"ANNIE_TEXT_CHAT": "qwen4"})
    env = {"ANNIE_TEXT_CHAT": "qwen4", "DASHSCOPE_API_KEY": "offline"}
    adapter = text_writer_factory(llm, env)()
    assert adapter.model == "qwen4-max"
    asyncio.run(adapter.close())
    custom = text_writer_factory(llm, {**env, "ANNIE_TEXT_MODEL": "kimi-k3.1-pro"})()
    assert custom.model == "kimi-k3.1-pro"
    asyncio.run(custom.close())
    # Default mode keeps one unified persona table for both Realtime and the text writer.
    assert dialogue_profiles(ROOT, env) == dialogue_profiles(ROOT, {})


def test_direct_reply_uses_existing_tts_syncs_visible_pair_and_keeps_one_turn(tmp_path):
    class Speech:
        def __init__(self):
            self.chunks, self.ended = [], []

        async def feed(self, turn_id, identity, text):
            self.chunks.append(text)

        async def finish(self, turn_id):
            self.ended.append(turn_id)

    async def run():
        async with project(tmp_path, Writer()) as (rt, c):
            assert c.mind is None and c.snapshot()["text_writer"] == "offline"
            c.speech = tts = Speech()
            try:
                accepted = await rt.realtime_text("a", "猫叫豆包")
                await c._text_job
            finally:
                c.speech = None
            tid = accepted["turn_id"]
            assert tts.ended == [tid] and "".join(tts.chunks) == "记住啦，豆包。"
            assert not sent(c, "response.create")
            items = [e["item"] for e in sent(c, "conversation.item.create")]
            assert [(x["role"], x["content"][0]["text"]) for x in items] == [
                ("user", "猫叫豆包"), ("assistant", "记住啦，豆包。")]
            assert c._timeline_snapshot(tid)["model"] == "offline"
            assert [r["turn_id"] for r in c.robot.recent_context()] == [tid]
            await c.robot.ledger.flush()
            assert rt.store.recent_conversation_context("a", "default", "annie", 8)[0]["turn_id"] == tid
            await rt.realtime_text("a", "眨眼", writer="realtime")
            assert len(sent(c, "response.create")) == 1
            assert len(c.text_writer.calls) == 1
            await c.cancel()
            await c.submit_text("有人轻拍肩膀", source="external")
            assert len(sent(c, "response.create")) == 2 and len(c.text_writer.calls) == 1
            await c.cancel()
    asyncio.run(run())


def test_history_reuses_realtime_without_unplayed_or_private_text(tmp_path):
    async def run():
        async with project(tmp_path, Writer()) as (rt, c):
            c.robot.context_cache = [
                row("p", "私密内容", "私密回复", private_memory=True, input_mode="text"),
                row("a", "给小猫起名麻花", "没说出口", input_mode="audio"),
                row("b", "音频", "完整的草稿", input_mode="audio", assistant_spoken_text="确认播完",
                    playback_evidence_status="speaker_reported_drained")]
            await rt.realtime_text("a", "店名", writer="realtime")
            await c.handle({"type": "response.text.delta", "delta": "借伞书屋"}, c.robot.generation)
            await c.handle({"type": "response.done", "response": {"status": "completed"}}, c.robot.generation)
            await rt.realtime_text("a", "继续", writer="qwen4")
            await c._text_job
            prompt = str(c.text_writer.calls[-1])
            assert "确认播完" in prompt and "借伞书屋" in prompt
            assert "给小猫起名麻花" in prompt and "麻花" not in c.text_writer.calls[-1][0]["content"]
            assert all(x not in prompt for x in ("私密", "没说出口", "完整的草稿"))
    asyncio.run(run())


@pytest.mark.parametrize("failure", ["timeout", "error", "partial"])
def test_only_before_output_can_realtime_take_the_same_turn(tmp_path, monkeypatch, failure):
    class Broken(Writer):
        async def stream(self, data):
            if failure == "timeout":
                await asyncio.Event().wait()
            if failure == "partial":
                yield "我已经开始说话了。"
            raise ValueError("bad stream")

    async def run():
        monkeypatch.setattr(text_chat, "FIRST_TOKEN_SECONDS", .03)
        async with project(tmp_path, Broken()) as (rt, c):
            accepted = await rt.realtime_text("a", "在吗")
            await c._text_job
            tid = accepted["turn_id"]
            if failure == "partial":
                assert not sent(c, "response.create") and not c.robot.recent_context()
                assert c.robot.turn_cache[tid]["status"] == "failed"
                assert not any(e["kind"] == "text_writer.fallback" for e in c.events)
            else:
                assert len(sent(c, "response.create")) == len(sent(c, "conversation.item.create")) == 1
                assert c.turn_id == tid and c._writer_fallback
                assert [e["turn_id"] for e in c.events if e["kind"] == "text_writer.fallback"] == [tid]
                await c.handle({"type": "response.text.delta", "delta": "在呀。"}, c.robot.generation)
                await c.handle({"type": "response.done", "response": {"status": "completed"}}, c.robot.generation)
                assert c._timeline_snapshot(tid)["model"] == c.model
                assert c.robot.turn_cache[tid]["assistant_generated_text"] == "在呀。"
                assert not c._writer_fallback
            assert [e["turn_id"] for e in c.events if e["kind"] == "turn.done"] == [tid]
    asyncio.run(run())


@pytest.mark.parametrize("stop", ["local", "mic"])
def test_keyboard_yields_to_cancel_and_speech_without_leaking_text(tmp_path, stop):
    async def run():
        writer = Writer(asyncio.Event())
        async with project(tmp_path, writer) as (rt, c):
            result = await rt.realtime_text("a", "稍等")
            job = c._text_job
            await writer.started.wait()
            with pytest.raises(RobotUnavailableError):
                await rt.realtime_text("a", "重复提交")
            if stop == "local":
                await c.cancel()
            else:
                await c.handle({"type": "input_audio_buffer.speech_started", "item_id": "voice"},
                               c.robot.generation)
            writer.gate.set()
            await asyncio.gather(job, return_exceptions=True)
            assert c.robot.turn_cache[result["turn_id"]]["status"] == "cancelled"
            assert not c.robot.recent_context() and not sent(c, "conversation.item.create")
            assert not sent(c, "response.create")
    asyncio.run(run())


def test_final_asr_after_done_supplies_only_the_question_to_keyboard(tmp_path):
    async def run():
        async with project(tmp_path, Writer()) as (rt, c):
            c._create_turn("", audio=True)
            tid = c.turn_id
            c.text = "没确认播完的答案"
            c.speech = object()
            try:
                c._finish("completed")
            finally:
                c.speech = None
            assert not c.robot.recent_context()
            event = {"type": "conversation.item.input_audio_transcription.completed",
                     "item_id": "a2", "transcript": "我给猫起名叫麻花。"}
            await c.handle(event, c.robot.generation)
            assert [t["turn_id"] for t in c.robot.recent_context()] == [tid]
            await rt.realtime_text("a", "猫叫什么？")
            await c._text_job
            data = c.text_writer.calls[-1]
            assert "我给猫起名叫麻花。" in data[-1]["content"]
            assert "没确认播完" not in str(data)
    asyncio.run(run())


def test_unified_persona_and_long_term_memory_recall(tmp_path, monkeypatch):
    class MemoryStub:
        def __init__(self, *, slow=False):
            self.slow = slow
            self.queries = []

        async def recall_hint(self, robot, persona, query, previous=""):
            self.queries.append((robot, persona, query, previous))
            if self.slow:
                await asyncio.sleep(0.2)
            return "\n【你记得的相关旧事】[3天前] 用户养了一只叫糯米的橘猫，对芒果过敏。"

    async def run():
        async with project(tmp_path, Writer()) as (rt, c):
            c.self_notes = "头顶戴着一枚蓝色发卡。"
            c._memory_bootstrap = "【记忆摘要】用户平时住在杭州。"
            c._recap_text = "刚才聊了雨天书店。"
            c._recap_key = (c.robot.persona_id, c.robot.chat_id)
            c._recap_last_t = 1e18
            c.social_state["reply_length"] = {"value": "short", "source": "user_setting",
                                              "generation": c.robot.generation}
            c.memory = mem = MemoryStub()
            await rt.realtime_text("a", "我家猫叫什么来着？")
            await c._text_job
            data = c.text_writer.calls[-1]
            system, user_msg = data[0]["content"], data[-1]["content"]
            # Unified persona from personas.toml + self_notes + reply preference + clock.
            assert "脑子转得飞快的机灵鬼" in system
            assert "蓝色发卡" in system
            assert "用户偏好简短" in system
            # Long-term memory (BM25 recall + bootstrap + recap) stays in user context, not system.
            for fact in ("糯米", "芒果过敏", "住在杭州", "雨天书店"):
                assert fact in user_msg and fact not in system
            assert mem.queries and mem.queries[-1][:3] == ("a", "annie", "我家猫叫什么来着？")
            assert "糯米" in c._memory_recall
            started = [e for e in c.events if e["kind"] == "llm.request_started"][-1]
            assert started["memory_chars"] > 0 and started["recall_ms"] >= 0

            # Slow recall fails open within budget without failing the turn.
            monkeypatch.setattr(text_chat, "RECALL_BUDGET_SECONDS", 0.02)
            c.memory = MemoryStub(slow=True)
            await rt.realtime_text("a", "今天吃点啥")
            await c._text_job
            assert any(e["kind"] == "memory.recall.failed" for e in c.events)
            assert c.robot.recent_context()[-1]["status"] == "completed"
    asyncio.run(run())


def test_real_sqlite_memory_service_and_style_switch_unify_writer_and_realtime(tmp_path):
    class NoopChat:
        async def complete(self, system, user, *, max_tokens=200):
            return '{"ops": []}'

        async def close(self):
            return None

    async def run():
        writer = Writer()
        rt = HarborRuntime(
            [RobotConfig("a", room_id="roomv2")], tmp_path / "real_mem.db",
            realtime_key="offline", realtime_socket_factory=FakeSocket,
            memory_chat=NoopChat(),
            persona_profiles=dialogue_profiles(ROOT, {"ANNIE_TEXT_CHAT": "qwen4"}),
            self_notes={"a": "头顶有一根会晃的小天线"},
            text_writer_factory=lambda: writer,
        )
        await ready(rt)
        c = rt.realtime["a"]
        try:
            await rt.memory.put("a", "annie", "semantic", "cat", "用户养了一只叫糯米的橘猫。", importance=0.9)
            await rt.memory.put("a", "annie", "semantic", "allergy", "用户对芒果过敏，不能吃芒果。", importance=0.95)
            # Wait briefly for Realtime's async bootstrap refresh to pick up the canonical SQLite rows.
            for _ in range(40):
                if "糯米" in c._memory_bootstrap:
                    break
                await asyncio.sleep(0.02)
            assert "糯米" in c._memory_bootstrap

            # Switch active persona style to 毒舌 via social_state: both Realtime and text writer must follow.
            c.social_state["persona_style"] = {
                "value": "annie-savage", "source": "user_setting", "generation": c.robot.generation,
            }
            await rt.realtime_text("a", "帮我推荐点芒果味零食，顺便提一下我家橘猫。")
            await c._text_job
            system, user_msg = writer.calls[-1][0]["content"], writer.calls[-1][-1]["content"]
            assert "嘴比刀快的毒舌" in system and "头顶有一根会晃的小天线" in system
            assert "糯米" in user_msg and "芒果过敏" in user_msg
            assert "糯米" not in system and "芒果过敏" not in system
            # Local BM25 recall also updated Realtime's cached recall hint.
            assert "芒果过敏" in c._memory_recall or "糯米" in c._memory_recall
        finally:
            await rt.close()
            assert writer.closed
    asyncio.run(run())
