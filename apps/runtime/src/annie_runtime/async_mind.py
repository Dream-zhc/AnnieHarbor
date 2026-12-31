"""One robot, one reply writer, one cancellable after-turn worker. No authority to speak."""

import asyncio
import time
from collections import deque
from contextlib import aclosing

from annie_brain import mind_context, mind_memory, mind_reply


class AsyncMind:
    def __init__(self, client, writer, background, *, evidence=False, idle_seconds=15,
                 quick_timeout=5, deep_timeout=12, cue_ttl=90, recall_ms=60):
        self.client = client
        self.writer, self.background = writer, background
        self.evidence = evidence
        self.idle_seconds, self.quick_timeout = idle_seconds, quick_timeout
        self.deep_timeout, self.cue_ttl, self.recall_ms = deep_timeout, cue_ttl, recall_ms
        self.notes = deque(maxlen=8)
        self.recent = deque(maxlen=2)
        self.revision = 0
        self.scope = self.cue = self.job = None
        self.closed = False
        self.memory_hint = ""
        self.using_evidence = False
        self.authorized = set()
        self.blocked = set()
        self.tasks = set()
        self.worker_slot = asyncio.Lock()
        self.stats = {"ready": 0, "timeout": 0, "invalid": 0, "discarded": 0, "deep": 0}

    def owner(self, audio):
        if not audio:
            return "text"  # scoped to the selected Chat; never the person in the camera
        service = self.client.inner_life
        if service is None:
            return None
        name = service._partner(self.client.robot.config.robot_id, alone=True)
        return "person:" + name if name and name not in self.blocked else None

    def forget_person(self, name):
        self.blocked.add(name)
        if self.scope and self.scope[1] == "person:" + name:
            self.invalidate()
        robot = self.client.robot
        robot.ledger.enqueue("clear_mind_owner", robot.config.robot_id, "person:" + name)
        if self.client.memory:
            self.client.memory._changed(robot.config.robot_id)
        self.client.visual_changed()

    def cancel_job(self):
        if self.job and not self.job.done():
            self.job.cancel()
        self.job = None

    def mutation(self):
        if self.using_evidence and self.client._mind_turn:
            # A correction/forget can race an HTTP stream after the prompt left.
            self.client._finish("cancelled", cancel_source="memory_changed")
        self.memory_hint = ""
        self.authorized.clear()
        self.recent.clear()
        self.cue = None
        self.cancel_job()
        self.notes.clear()

    def audio_hint(self, query):
        if not query.strip() or not self.current() or self.scope[1] == "text":
            return ""
        return self.hint(query, audio=True) + self.memory_hint

    async def audio_recall(self, turn, query):
        revision = self.revision
        hits = await self.recall(query, previous=self.notes[-1][0] if self.notes else "")
        if (revision == self.revision and self.client.turn_id == turn
                and self.client._recall_task is asyncio.current_task() and self.current()):
            self.memory_hint = mind_memory.render(hits, time.time_ns() // 1_000_000)
            self.client.visual_changed()

    async def tool_recall(self, query):
        hits = await self.recall(query, tool=True)
        evidence = [{k: hit["row"][k] for k in ("id", "version", "kind", "fact_key", "text")}
                    for hit in hits]
        self.authorized.update((r["id"], r["version"]) for r in evidence)
        return {"status": "ok", "evidence": evidence}

    def _scope(self, owner):
        c = self.client
        robot = c.robot
        audience = c.inner_life.audience[robot.config.robot_id] if c.inner_life and owner != "text" else 0
        return (robot.session_state(), owner, audience, (c.active_persona_profile() or {}).get("label"))

    def current(self):
        if self.closed or not self.scope:
            return False
        return self.scope == self._scope(self.owner(self.scope[1] != "text"))

    def invalidate(self, *, clear=True):
        self.revision += 1
        self.cancel_job()
        self.using_evidence = False
        self.cue = None
        self.memory_hint = ""
        self.authorized.clear()
        if clear:
            self.scope = None
            self.notes.clear()
            self.recent.clear()

    def begin(self, audio):
        owner = self.owner(audio)
        scope = self._scope(owner) if owner else None
        saved = self.cue if scope and self.scope == scope else None
        self.invalidate(clear=not scope or self.scope != scope)
        self.scope, self.cue = scope, saved
        return owner

    def hint(self, query, *, audio):
        if (not self.cue or not self.current() or (self.scope[1] == "text") == audio
                or time.monotonic() >= self.cue[1]):
            return ""
        return self.cue[0].for_query(query)

    def complete(self, user, reply):
        self.cue = None
        if not self.current() or not user.strip():
            return
        self.notes.append((user[:500], reply[:500]))
        if not self.background or not mind_context.should_note(user):
            return
        self.job = asyncio.create_task(self._after(self.revision, list(self.notes)),
                                       name=f"after-turn:{self.client.robot.config.robot_id}")
        self.tasks.add(self.job)
        self.job.add_done_callback(self.tasks.discard)

    async def _after(self, revision, turns):
        def valid():
            return (self.job is asyncio.current_task() and revision == self.revision and self.current()
                    and not self.client.speech_active and not self.client.turn_id)
        try:
            async with self.worker_slot:
                for deep in (False, True):
                    if deep:
                        if not self.idle_seconds or len(turns) < 2:
                            return
                        await asyncio.sleep(self.idle_seconds)
                    if not valid() or (deep and self.client._her_reply_out()):
                        return
                    started = time.monotonic()
                    try:
                        async with asyncio.timeout(self.deep_timeout if deep else self.quick_timeout):
                            raw = await self.background.complete(mind_context.request(turns, deep),
                                                                 thinking=deep)
                        cue = mind_context.parse(raw, turns[-1][0])
                    except TimeoutError:
                        self.stats["timeout"] += 1
                        continue
                    except ValueError as exc:
                        self.stats["invalid"] += 1
                        self.client.publish("mind.skipped", thinking=deep, reason=type(exc).__name__)
                        continue
                    if not valid():
                        self.stats["discarded"] += 1
                        return
                    if cue is None:
                        continue
                    self.cue = (cue, time.monotonic() + self.cue_ttl)
                    self.stats["ready"] += 1
                    self.stats["deep"] += int(deep)
                    self.client.publish("mind.ready", thinking=deep,
                                        elapsed_ms=round(1000 * (time.monotonic() - started)))
                    if self.scope[1] != "text":
                        self.client.visual_changed()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.stats["invalid"] += 1
            self.client.publish("mind.skipped", reason=type(exc).__name__)

    async def recall(self, query, *, previous="", tool=False):
        c = self.client
        if not c.memory or not self.current():
            return []
        revision = self.revision
        state, owner, *_ = self.scope
        recent = {v for group in self.recent for v in group}
        try:
            async with asyncio.timeout(2 if tool else self.recall_ms / 1000):
                hits = await c.memory.scoped_recall(
                    state["robot_id"], state["persona_id"], state["chat_id"], owner, query,
                    previous=previous, recent=recent, tool=tool)
        except Exception as exc:
            c.publish("memory.recall.failed", reason=type(exc).__name__)
            return []
        if self.revision != revision or not self.current():
            return []
        if not tool:
            self.recent.append([(h["row"]["id"], h["row"]["version"]) for h in hits])
        return hits

    async def write(self, turn_id, user):
        c = self.client
        revision = self.revision

        def valid():
            return (self.revision == revision and self.current() and turn_id == c.turn_id
                    and c.ready and not c.speech_active and not c._stopping)

        def deliver(chunk):
            if not chunk:
                return
            if c.first_text_ms is None:
                c.first_text_ms = round((time.perf_counter() - c.began) * 1000, 2)
            c.text += chunk
            c.publish("text.delta", turn_id=turn_id, delta=chunk, text=c.text)

        try:
            started = time.perf_counter()
            hits = await self.recall(user, previous=self.notes[-1][0] if self.notes else "")
            recall_ms = round((time.perf_counter() - started) * 1000, 2)
            if not valid():
                return
            profile = c.active_persona_profile() or {}
            memory = mind_memory.render(hits, time.time_ns() // 1_000_000)
            self.using_evidence = bool(memory or self.notes)
            cue = self.hint(user, audio=False)
            data = mind_reply.messages(profile["dialogue_voice"], user, list(self.notes),
                                       visual=c._fresh_visual() or "", memory=memory,
                                       inner=cue, evidence=self.evidence)
            c.publish("llm.request_started", turn_id=turn_id, model=self.writer.model,
                      recalled=len(hits), recall_ms=recall_ms, cue_used=bool(cue))
            async with aclosing(self.writer.stream(data)) as stream:
                async for piece in stream:
                    if not valid():
                        return
                    deliver(c._stage_filter(c._thinking.feed(piece)))
            if valid():
                deliver(c._stage_filter("", final=True))
                if c.text.strip():
                    c.publish("text.done", turn_id=turn_id, text=c.text)
                    c._finish("completed")
                else:
                    c._finish("failed", cancel_source="empty_text")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if valid():
                c.publish("mind.failed", turn_id=turn_id, reason=type(exc).__name__)
                c._finish("failed", cancel_source="mind_failed")
        finally:
            if turn_id == c.turn_id:
                c._finish("cancelled", cancel_source="mind_preempted")

    async def close(self):
        self.closed = True
        self.invalidate()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for adapter in (self.writer, self.background):
            if adapter:
                await adapter.close()
