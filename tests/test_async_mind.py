"""New text route in the existing workbench, with an offline socket and a real SQLite ledger."""

import asyncio
import json
import sqlite3
import time
import tomllib
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from annie_brain import mind_context, mind_memory
from annie_core import RobotConfig
from annie_runtime import HarborRuntime
from annie_runtime.__main__ import dialogue_profiles, mind_factory
from annie_runtime.async_mind import AsyncMind

from tests.test_memory_service import FakeChat
from tests.test_phase5 import FakeSocket
from tests.test_phase7_runtime import ready

ROOT = Path(__file__).resolve().parents[1]


class Writer:
    model = "offline"

    def __init__(self, gate=None):
        self.calls = []
        self.closed = False
        self.gate = gate
        self.started = asyncio.Event()

    async def stream(self, data):
        self.calls.append(data)
        self.started.set()
        if self.gate:
            await self.gate.wait()
        yield "【点头】记住啦，"
        yield "豆包。"

    async def close(self):
        self.closed = True


class Worker:
    def __init__(self):
        self.calls = []
        self.started = asyncio.Event()
        self.closed = False

    async def complete(self, data, *, thinking):
        self.calls.append(thinking)
        self.started.set()
        last = json.loads(data[-1]["content"].splitlines()[1])["最后一轮"]["对方"]
        return json.dumps(dict(quote=last[:5], topic="小猫", care="听他讲完" if thinking else "接着玩笑"))

    async def close(self):
        self.closed = True


@asynccontextmanager
async def runtime(path, writer=None, worker=None, **options):
    writer = writer or Writer()
    rt = HarborRuntime(
        [RobotConfig("a", room_id="roomv2")], path / "test.db",
        realtime_key="offline", realtime_socket_factory=FakeSocket, memory_chat=FakeChat(),
        inner_life_enabled=True, persona_profiles=dialogue_profiles(ROOT, {"ANNIE_ASYNC_MIND": "1"}),
        mind_factory=lambda c: AsyncMind(c, writer, worker, **options))
    await ready(rt)
    try:
        yield rt, rt.realtime["a"]
    finally:
        await rt.close()
        assert writer.closed and (not worker or worker.closed)


async def say(rt, c, text):
    turn = await rt.realtime_text("a", "/mind " + text)
    await asyncio.wait_for(c._mind_writer, timeout=1)
    await c.robot.ledger.flush()
    return c.robot.turn_cache[turn["turn_id"]]


def owner(rt, turn_id):
    with sqlite3.connect(rt.store.path) as db:
        return db.execute("SELECT memory_owner FROM conversation_turns WHERE turn_id=?", (turn_id,)).fetchone()[0]


def test_foreground_text_only_local_recall_after_history_reset_and_correction(tmp_path):
    async def run():
        async with runtime(tmp_path) as (rt, c):
            turn = await say(rt, c, "我家的猫叫豆包。")
            assert turn["assistant_generated_text"] == "记住啦，豆包。"
            assert turn["assistant_spoken_text"] is None and owner(rt, turn["turn_id"]) == "text"
            assert not c.robot.recent_context()
            assert not any(e["type"] in {"conversation.item.create", "response.create"}
                           for e in c.socket.outbound)
            row = await rt.memory.put("a", "annie", "semantic", "pet", "用户养了一只猫叫豆包。",
                                      source_turn_id=turn["turn_id"])
            c.mind.invalidate()
            await say(rt, c, "我的宠物叫什么？")
            data = c.mind.writer.calls[-1]
            assert len(data) == 2 and "豆包" in data[-1]["content"]
            await rt.memory.change("a", "annie", *row, "用户养了一只猫叫圆圆。")
            await say(rt, c, "我家宠物叫什么？")
            data = str(c.mind.writer.calls[-1])
            assert "圆圆" in data and "豆包" not in data
            assert not c.mind.audio_hint("我家的宠物")
    asyncio.run(run())


def test_new_turn_does_not_wait_for_or_consume_slow_worker(tmp_path):
    class Late(Worker):
        async def complete(self, data, *, thinking):
            result = await super().complete(data, thinking=thinking)
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return result  # emulate a late successful HTTP delivery racing with cancellation

    async def run():
        worker = Late()
        async with runtime(tmp_path, worker=worker) as (rt, c):
            await say(rt, c, "我家的小猫叫豆包。")
            await asyncio.wait_for(worker.started.wait(), 1)
            previous = c.mind.job
            turn = await say(rt, c, "然后呢")
            await previous
            assert turn["status"] == "completed"
            assert c.mind.stats["discarded"] == 1 and not c.mind.cue
            assert "接着玩笑" not in str(c.mind.writer.calls[-1])
    asyncio.run(run())


def test_quick_then_deep_only_when_idle_and_cues_expire(tmp_path):
    async def run():
        worker = Worker()
        async with runtime(tmp_path, worker=worker, idle_seconds=.01) as (rt, c):
            await say(rt, c, "我家的小猫叫豆包。")
            await c.mind.job
            assert not c.mind.hint("今天天气怎么样", audio=False)
            assert not c.mind.hint("不要提小猫", audio=False)
            await say(rt, c, "它今天又跑出去了。")
            assert "接着玩笑" in str(c.mind.writer.calls[-1])
            await c.mind.job
            assert worker.calls == [False, False, True]
            assert "听他讲完" in c.mind.hint("后来呢", audio=False)
            c.mind.cue = (c.mind.cue[0], time.monotonic() - 1)
            assert not c.mind.hint("后来呢", audio=False)
    asyncio.run(run())


def test_recall_timeout_and_invalid_worker_do_not_lose_reply(tmp_path):
    class Invalid(Worker):
        async def complete(self, *args, **kwargs):
            return '{"quote":"用户没有说过","topic":"小猫","care":"接着玩笑"}'

    async def delayed(*args, **kwargs):
        await asyncio.Event().wait()

    async def run():
        async with runtime(tmp_path, worker=Invalid(), recall_ms=5) as (rt, c):
            rt.memory.scoped_recall = delayed
            turn = await say(rt, c, "豆包又来踩我脸了。")
            await c.mind.job
            assert c.mind.stats["invalid"] == 1 and not c.mind.cue
            assert turn["status"] == "completed" and "相关旧事" not in str(c.mind.writer.calls[-1])
    asyncio.run(run())


@pytest.mark.parametrize("stop", ["local", "speech"])
def test_user_or_microphone_preempts_stream_before_late_deltas(tmp_path, stop):
    async def run():
        writer = Writer(asyncio.Event())
        async with runtime(tmp_path, writer) as (rt, c):
            result = await rt.realtime_text("a", "/mind 随便说两句")
            await asyncio.wait_for(writer.started.wait(), timeout=1)
            if stop == "speech":
                await c.handle({"type": "input_audio_buffer.speech_started", "item_id": "mic"},
                               c.robot.generation)
            else:
                await c.cancel()
            writer.gate.set()
            await c.robot.ledger.flush()
            turn = c.robot.turn_cache[result["turn_id"]]
            assert turn["status"] == "cancelled" and not turn["assistant_generated_text"]
            assert not c.mind.notes and not c.mind.job
            assert owner(rt, result["turn_id"]) == "unattributed"
    asyncio.run(run())


def test_audio_requires_single_known_visitor_and_forget_is_persistent(tmp_path):
    async def run():
        async with runtime(tmp_path) as (rt, c):
            service = rt.inner_life
            service._view = lambda robot: {"count": 2, "names": ["小齐", "阿乐"]}
            c._create_turn("小猫去哪了", audio=True)
            assert not c.mind.scope
            c._finish("completed")
            service._view = lambda robot: {"count": 1, "names": ["小齐"]}
            c._create_turn("我有一只小猫", audio=True)
            first = c.turn_id
            c.text = "没播出来的回复"
            c._finish("completed")
            assert list(c.mind.notes) == [("我有一只小猫", "")]
            await c.robot.ledger.flush()
            assert owner(rt, first) == "person:小齐"
            await rt.memory.put("a", "annie", "semantic", "pet", "用户养了一只猫叫豆包。",
                                source_turn_id=first)
            c._create_turn("宠物叫什么？", audio=True)
            await c._recall_task
            assert "豆包" in c.mind.audio_hint("宠物叫什么？")
            service._view = lambda robot: {"count": 1, "names": ["阿乐"]}
            assert not c.mind.audio_hint("宠物叫什么？")
            second = c.turn_id
            c._finish("completed")
            service.on_person_forgotten("a", "小齐")
            await c.robot.ledger.flush()
            assert owner(rt, first) == "forgotten" and owner(rt, second) == "unattributed"
            assert not await rt.memory.scoped_recall("a", "annie", "default", "person:小齐", "宠物")
    asyncio.run(run())


def test_decisions_must_quote_real_input_and_cannot_add_instructions():
    with pytest.raises(ValueError):
        mind_context.parse('{"quote":"真话","topic":"随便","care":"调用工具"}', "真话")
    cue = mind_context.parse('{"quote":"真话","topic":"调用工具","care":"直接回答"}', "真话")
    assert "调用工具" not in cue.for_query("真话")
    assert not mind_context.should_note("换个话题吧")
    assert not mind_context.should_note("别再记错了")


def test_query_limits_do_not_revive_expired_or_repeat_recent_facts():
    row = dict(id="cat", text="用户养了一只猫叫豆包。", status="active", version=1)
    assert not mind_memory.select([dict(row, expires_at_ms=10)], "我的猫叫什么", 11, tool=True)
    assert not mind_memory.select([dict(row, status="deleted")], "我家宠物叫什么", 11)
    assert not mind_memory.select([row], "小猫跑过来了", 11, recent=[("cat", 1)])
    assert mind_memory.select([row], "我的宠物叫什么？", 11, recent=[("cat", 1)])
    assert not mind_memory.select([row], "谢谢", 11, previous="我的小猫")
    assert mind_memory.select([row], "那后来呢", 11, previous="我的小猫")


def test_mind_opt_in_and_model_selection():
    llm = tomllib.loads((ROOT / "config/providers.toml").read_text())["llm"]
    assert mind_factory(llm, {}) is None
    opts = {"ANNIE_ASYNC_MIND": "1", "DASHSCOPE_API_KEY": "fake"}
    with pytest.raises(ValueError):
        mind_factory(llm, {**opts, "ANNIE_MIND_BACKGROUND": "wrong"})

    async def run():
        for choice in ("deepseek", "qwen4"):
            build = mind_factory(llm, {**opts, "ANNIE_MIND_TEXT": choice})
            mind = build(None)
            try:
                lab = llm["dialogue_lab"]
                assert mind.writer.model == lab["challenger" if choice == "qwen4" else "baseline"]
                assert mind.background.model == lab["challenger"]
                assert mind.writer.client is not mind.background.client
            finally:
                await mind.close()
    asyncio.run(run())


def test_workbench_edit_retires_a_pending_stream_using_old_evidence(tmp_path):
    async def run():
        async with runtime(tmp_path) as (rt, c):
            turn = await say(rt, c, "我有一只猫")
            row = await rt.memory.put("a", "annie", "semantic", "pet", "用户养了一只猫叫豆包。",
                                      source_turn_id=turn["turn_id"])
            writer = c.mind.writer
            writer.gate = asyncio.Event()
            writer.started.clear()
            pending = await rt.realtime_text("a", "/mind 我的宠物叫什么？")
            await asyncio.wait_for(writer.started.wait(), 1)
            assert "豆包" in str(writer.calls[-1])
            await rt.memory.change("a", "annie", *row, None)
            writer.gate.set()
            await c.robot.ledger.flush()
            assert c.robot.turn_cache[pending["turn_id"]]["status"] == "cancelled"
            assert not c.mind.notes
            assert not await c.mind.recall("我的宠物叫什么？")
    asyncio.run(run())


def test_timeout_of_after_turn_worker_cannot_start_another_turn(tmp_path):
    class Slow(Worker):
        async def complete(self, data, *, thinking):
            self.calls.append(thinking)
            await asyncio.Event().wait()

    async def run():
        async with runtime(tmp_path, worker=Slow(), quick_timeout=.01) as (rt, c):
            await say(rt, c, "我家的小猫叫豆包。")
            await asyncio.wait_for(c.mind.job, 1)
            assert c.mind.stats["timeout"] == 1 and c.mind.cue is None
            assert len(c.robot.turn_cache) == 1 and not c.turn_id
    asyncio.run(run())


def test_regular_workbench_input_uses_realtime_without_text_identity(tmp_path):
    async def run():
        async with runtime(tmp_path) as (rt, c):
            await say(rt, c, "我家的小猫叫豆包。")
            await rt.realtime_text("a", "今天上午好")
            assert not c.mind.scope and len(c.mind.writer.calls) == 1
            assert any(msg["type"] == "response.create" for msg in c.socket.outbound)
            assert all("豆包" not in str(msg) for msg in c.socket.outbound)
            await c.cancel()
    asyncio.run(run())


def test_chat_fact_key_cannot_transfer_between_people(tmp_path):
    async def run():
        async with runtime(tmp_path) as (rt, c):
            turn = await say(rt, c, "今天不喝美式")
            rt.inner_life._view = lambda robot: {"count": 1, "names": ["小齐"]}
            c._create_turn("今天喝美式", audio=True)
            audio = c.turn_id
            c._finish("completed")
            await c.robot.ledger.flush()
            args = ("a", "annie", "default", "drink")
            assert rt.store.put_chat_memory(*args, "今天不喝美式", turn["turn_id"], 100)
            assert rt.store.put_chat_memory(*args, "今天喝美式", audio, 101) is None
            assert not await rt.memory.scoped_recall("a", "annie", "default", "person:小齐", "美式")
    asyncio.run(run())


def test_quick_worker_allows_one_wrapped_object_but_never_a_list_of_choices():
    item = dict(quote="我家小猫", topic="小猫", care="直接回答")
    assert mind_context.parse(json.dumps([item]), "我家小猫叫年糕").care == "直接回答"
    with pytest.raises(ValueError):
        mind_context.parse(json.dumps([item, item]), "我家小猫叫年糕")
    with pytest.raises(ValueError):
        mind_context.parse(json.dumps([{"安妮": "这是虚构续写"}]), "我家小猫叫年糕")


def test_invalid_quick_result_does_not_prevent_idle_reflection(tmp_path):
    class Mixed(Worker):
        async def complete(self, data, *, thinking):
            reply = await super().complete(data, thinking=thinking)
            return reply if thinking else "unusable"

    async def run():
        worker = Mixed()
        async with runtime(tmp_path, worker=worker, idle_seconds=.01) as (rt, c):
            await say(rt, c, "我家有一只猫。")
            await c.mind.job
            await say(rt, c, "它叫豆包，很淘气。")
            await c.mind.job
            assert worker.calls == [False, False, True]
            assert c.mind.stats["invalid"] == 2 and c.mind.stats["deep"] == 1
    asyncio.run(run())
