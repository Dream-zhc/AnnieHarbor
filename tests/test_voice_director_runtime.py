"""Offline Realtime socket, actual event admission and a cancellable fake HTTP adapter."""

import asyncio
import json
import tomllib
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from annie_adapters import mind_background
from annie_brain import voice_director as voice
from annie_core import RobotConfig
from annie_runtime import HarborRuntime, voice_director
from annie_runtime.__main__ import dialogue_profiles, director_factory

from tests.test_phase5 import FakeSocket
from tests.test_phase7_runtime import ready
from tests.test_phase8_events import touch

ROOT = Path(__file__).resolve().parents[1]
LLM = tomllib.loads((ROOT / "config/providers.toml").read_text())["llm"]
PLAN = '{"mood":"好奇","move":"接梗","pace":"一句","focus":"猫咪"}'
HINT = voice.parse(PLAN, [("我家的猫咪", "")]).hint()


class Worker:
    def __init__(self, url, key, model):
        assert (url, key, model) == (LLM["chat_completions_url"], "offline", "qwen4-max")
        self.calls = []
        self.started = asyncio.Event()
        self.slow = self.closed = False

    async def complete(self, messages, *, thinking):
        self.calls.append((messages, thinking))
        self.started.set()
        if self.slow:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return PLAN  # late HTTP success must not win
        return PLAN

    async def close(self):
        self.closed = True


@asynccontextmanager
async def runtime(tmp_path, monkeypatch, mode="quick", style="classic"):
    monkeypatch.setattr(mind_background, "MindBackground", Worker)
    env = {"ANNIE_REALTIME_DIRECTOR": mode, "ANNIE_DIRECTOR_STYLE": style, "DASHSCOPE_API_KEY": "offline"}
    rt = HarborRuntime(
        [RobotConfig("a", room_id="roomv2")], tmp_path / "director.db",
        realtime_key="offline", realtime_socket_factory=FakeSocket, inner_life_enabled=True,
        persona_profiles=dialogue_profiles(ROOT, env), director_factory=director_factory(LLM, env))
    rt.bind_input_source("room:roomv2:main-event", ["a"])
    await ready(rt)
    c = rt.realtime["a"]
    worker = c.director.worker
    try:
        yield rt, c, worker
    finally:
        await rt.close()
        assert not worker or worker.closed


async def reply(c, text="那我认输。"):
    response = {"id": "r-" + c.turn_id}
    await c.handle({"type": "response.created", "response": response}, c.robot.generation)
    await c.handle({"type": "response.text.delta", "delta": text}, c.robot.generation)
    await c.handle({"type": "response.done", "response": dict(response, status="completed")},
                   c.robot.generation)


def latest_prompt(c, *, before_input=False):
    sent = c.socket.outbound
    if before_input:
        sent = sent[:max(i for i, e in enumerate(sent) if e["type"] == "conversation.item.create")]
    return next(e["session"]["instructions"] for e in reversed(sent) if e["type"] == "session.update")


async def until(predicate):
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(.005)


def test_default_off_solo_import_and_invalid_modes(tmp_path):
    assert director_factory({}, {}) is None
    assert "dialogue_voice" not in dialogue_profiles(ROOT, {})["annie"]
    path = tmp_path / "extra.toml"
    path.write_text('[personas.mai-local]\nlabel = "小雨"\nstyle = "留一点余地给对方。"')
    env = {"ANNIE_REALTIME_DIRECTOR": "solo", "ANNIE_MAIPROMPT_FILE": str(path)}
    assert director_factory({}, env)(None).worker is None
    profiles = dialogue_profiles(ROOT, env)
    assert all(p["dialogue_voice"] for p in profiles.values())
    assert "留一点余地" in profiles["mai-local"]["dialogue_voice"]
    with pytest.raises(ValueError, match="ANNIE_DIRECTOR_STYLE"):
        director_factory(LLM, dict(env, ANNIE_DIRECTOR_STYLE="unknown"))
    with pytest.raises(ValueError, match="ANNIE_REALTIME_DIRECTOR"):
        dialogue_profiles(ROOT, {"ANNIE_REALTIME_DIRECTOR": "both"})
    with pytest.raises(ValueError, match="DASHSCOPE_API_KEY"):
        director_factory(LLM, {"ANNIE_REALTIME_DIRECTOR": "quick"})


@pytest.mark.parametrize("mode", ["solo", "quick", "deep"])
def test_user_and_admitted_touch_use_realtime_and_the_prior_plan_once(tmp_path, monkeypatch, mode):
    async def run():
        async with runtime(tmp_path, monkeypatch, mode) as (rt, c, worker):
            assert voice.base_hint() in latest_prompt(c)
            await rt.realtime_text("a", "我家的猫咪")
            await reply(c)
            if worker:
                await c.director.job
                assert c.director.timeout == (12 if mode == "deep" else 5)
                assert worker.calls == [(voice.request(c.active_persona_profile()["dialogue_voice"],
                                                       [("我家的猫咪", "那我认输。")]), mode == "deep")]
            await rt.realtime_text("a", "猫咪也说你输了")
            assert (HINT in latest_prompt(c, before_input=True)) == bool(worker)
            await reply(c)
            if worker:
                await c.director.job
            rt.dispatch_room_event("room:roomv2:main-event", touch())
            await until(lambda: c.external_turn_id)
            assert rt.external_events("a")["events"][-1]["decision"] == "need_response"
            assert (HINT in latest_prompt(c, before_input=True)) == bool(worker)
            item = next(e["item"] for e in reversed(c.socket.outbound)
                        if e["type"] == "conversation.item.create")
            assert "非用户发言" in item["content"][0]["text"]
            assert "约定或暗号" in item["content"][0]["text"]
            assert not c.robot.cached_turn(c.turn_id)["user_text"]
            await reply(c)
            assert not c.director.hint
            await rt.realtime_text("a", "说点别的")
            assert HINT not in latest_prompt(c, before_input=True)
            assert sum(e["type"] == "response.create" for e in c.socket.outbound) == 4
            assert not worker or len(worker.calls) == 2
    asyncio.run(run())


def test_late_worker_cannot_delay_or_change_next_turn(tmp_path, monkeypatch):
    async def run():
        async with runtime(tmp_path, monkeypatch) as (rt, c, worker):
            worker.slow = True
            await rt.realtime_text("a", "我家的猫咪")
            await reply(c)
            await asyncio.wait_for(worker.started.wait(), 1)
            previous = c.director.job
            await asyncio.wait_for(rt.realtime_text("a", "下一题猫咪吃什么"), .5)
            await previous
            assert not c.director.hint and HINT not in latest_prompt(c)
            assert "下一题" not in str(worker.calls)
            assert c.director.stats["cancelled"] == 1
            c.director.timeout = .01
            await reply(c)
            await c.director.job
            assert not c.director.hint and c.director.stats["timeout"] == 1
    asyncio.run(run())


def test_expiry_and_non_sensor_withdraw_sent_hint(tmp_path, monkeypatch):
    async def run():
        async with runtime(tmp_path, monkeypatch) as (rt, c, worker):
            assert voice_director.HINT_SECONDS == 45
            monkeypatch.setattr(voice_director, "HINT_SECONDS", .45)
            for _ in range(2):
                await rt.realtime_text("a", "猫咪")
                await reply(c)
                await c.director.job
                await until(lambda: HINT in latest_prompt(c))
                if len(worker.calls) == 1:
                    await until(lambda: HINT not in latest_prompt(c))
            await c.submit_text("只回应这件事本身，不借机拉回之前的话题。", source="external")
            assert HINT not in latest_prompt(c, before_input=True)
            assert not c.director.history
    asyncio.run(run())


def test_audio_needs_same_visitor_and_uses_only_confirmed_speech(tmp_path, monkeypatch):
    async def run():
        async with runtime(tmp_path, monkeypatch) as (rt, c, worker):
            c._create_turn("猫咪", audio=True)
            await reply(c)
            assert not c.director.job
            view = {"count": 1, "names": ["小齐"]}
            rt.inner_life._view = lambda _: view
            c._create_turn("猫咪在哪", audio=True)
            first = c.robot.turn_cache[c.turn_id]
            await reply(c, "只生成没播放")
            await c.director.job
            assert "只生成没播放" not in str(worker.calls)
            first.update(playback_evidence_status="speaker_reported_drained", assistant_spoken_text="已播出")
            await until(lambda: HINT in latest_prompt(c))
            await c.handle({"type": "input_audio_buffer.speech_started", "item_id": "mic"},
                           c.robot.generation)
            await c.handle({"type": "conversation.item.input_audio_transcription.completed",
                            "item_id": "mic", "transcript": "猫咪回家了"}, c.robot.generation)
            assert c.director.stats["used"] == 1
            await reply(c)
            await c.director.job
            assert "已播出" in str(worker.calls[-1]) and "只生成没播放" not in str(worker.calls)
            view["names"] = ["小王"]
            assert HINT not in c._combined_instructions(None)
            assert not c.director.history
    asyncio.run(run())


def test_only_four_turns_and_no_stale_advice_after_cancel_or_revision(tmp_path, monkeypatch):
    async def run():
        async with runtime(tmp_path, monkeypatch) as (rt, c, worker):
            for i in range(5):
                await rt.realtime_text("a", f"猫咪第{i}回")
                await reply(c)
                await c.director.job
            data = json.loads(worker.calls[-1][0][-1]["content"].splitlines()[0])
            assert [r["对方"] for r in data["已经结束的交流"]] == [f"猫咪第{i}回" for i in range(1, 5)]
            assert c.director.hint
            c.robot.persona_revision += 1
            assert HINT not in c._combined_instructions(None)
            await rt.realtime_text("a", "猫咪又来了")
            await reply(c)
            await c.director.job
            assert c.director.hint
            await c.cancel()
            assert not c.director.hint
    asyncio.run(run())


def test_explicit_mind_and_voice_director_do_not_double_plan(tmp_path, monkeypatch):
    from annie_runtime.async_mind import AsyncMind

    from tests.test_async_mind import Worker as MindWorker
    from tests.test_async_mind import Writer

    async def run():
        async with runtime(tmp_path, monkeypatch) as (rt, c, worker):
            writer, old = Writer(), MindWorker()
            c.mind = AsyncMind(c, writer, old, idle_seconds=0)
            await rt.realtime_text("a", "/mind 我家的小猫叫豆包。")
            await c._mind_writer
            await c.mind.job
            assert old.calls == [False] and not worker.calls
            assert not any(e["type"] == "response.create" for e in c.socket.outbound)
            rt.inner_life._view = lambda _: {"count": 1, "names": ["小齐"]}
            c._create_turn("我家的猫咪叫豆包。", audio=True)
            await reply(c)
            await c.director.job
            assert old.calls == [False] and len(worker.calls) == 1
            assert len(writer.calls) == 1
    asyncio.run(run())


def test_final_transcript_after_reply_and_disconnect(tmp_path, monkeypatch):
    async def run():
        async with runtime(tmp_path, monkeypatch) as (rt, c, worker):
            rt.inner_life._view = lambda _: {"count": 1, "names": ["小齐"]}
            c._create_turn("", audio=True)
            await reply(c)
            assert not worker.calls
            await c.handle({"type": "conversation.item.input_audio_transcription.completed",
                            "item_id": "late", "transcript": "猫咪"}, c.robot.generation)
            await c.director.job
            assert c.director.hint and len(worker.calls) == 1
            previous = c.socket
            await previous.inbound.put(ConnectionError("offline test disconnect"))
            await until(lambda: previous.closed)
            assert not c.director.history and not c.director.hint and not c.director.expiry
            await until(lambda: c.ready and c.socket is not previous)
            assert HINT not in latest_prompt(c)
    asyncio.run(run())


@pytest.mark.parametrize("mode", ["solo", "quick", "deep"])
def test_conditional_style_and_sensor_in_real_session_update(tmp_path, monkeypatch, mode):
    from annie_brain import voice_beat

    async def plan(self, messages, *, thinking):
        self.calls.append((messages, thinking))
        return '{"talk":"留白","sensor":"陪伴","tone":"低声"}'

    async def run():
        monkeypatch.setattr(Worker, "complete", plan)
        async with runtime(tmp_path, monkeypatch, mode, "conditional") as (rt, c, worker):
            assert voice_beat.base_hint() in latest_prompt(c)
            await rt.realtime_text("a", "先让我静一会儿。")
            await reply(c, "好。")
            if worker:
                await c.director.job
                assert worker.calls[0][1] == (mode == "deep")
                assert "先让我静一会儿" in str(worker.calls)
            rt.dispatch_room_event("room:roomv2:main-event", touch())
            await until(lambda: c.external_turn_id)
            assert ("只给他一个在场的信号" in latest_prompt(c, before_input=True)) == bool(worker)
            item = next(e["item"] for e in reversed(c.socket.outbound)
                        if e["type"] == "conversation.item.create")
            assert "本轮没有人开口" in item["content"][0]["text"]
            await reply(c, "我在。")
            assert not c.director.hint
    asyncio.run(run())


@pytest.mark.parametrize("level", [1, 5])
def test_matched_director_only_in_matching_admitted_event(tmp_path, monkeypatch, level):
    async def plan(self, messages, *, thinking):
        return '{"when":"头顶","move":"按约接话"}'

    async def run():
        monkeypatch.setattr(Worker, "complete", plan)
        async with runtime(tmp_path, monkeypatch, "deep", "matched") as (rt, c, worker):
            await rt.realtime_text("a", "点一下你的头顶你就喊加油。")
            await reply(c, "好。")
            await c.director.job
            assert c.director.cue and not c.director.hint
            assert "现在就说出" not in latest_prompt(c)
            rt.dispatch_room_event("room:roomv2:main-event", touch(level=level))
            await until(lambda: c.external_turn_id)
            item = next(e["item"] for e in reversed(c.socket.outbound)
                        if e["type"] == "conversation.item.create")
            assert ("现在就说出" in item["content"][0]["text"]) == (level == 1)
            assert c.director.stats["used"] == (level == 1)
            await reply(c)
            assert not c.director.cue
    asyncio.run(run())


def dialogue_worker(monkeypatch):
    async def plan(self, messages, *, thinking):
        self.calls.append((messages, thinking))
        return '{"thread":"约定","row":1,"want":"守信用","when":"头顶","move":"按约接话"}'
    monkeypatch.setattr(Worker, "complete", plan)


def test_dialogue_is_only_selected_for_this_input_and_does_not_rewrite_history(tmp_path, monkeypatch):
    async def run():
        dialogue_worker(monkeypatch)
        async with runtime(tmp_path, monkeypatch, "quick", "dialogue") as (rt, c, worker):
            await rt.realtime_text("a", "咱俩比谁先笑，输的请客。")
            await reply(c, "行，我忍住。")
            await c.director.job
            assert c.director.direction and not c.director.hint
            assert "条件和分工" not in latest_prompt(c)
            current = "你笑了，谁请客？"
            await rt.realtime_text("a", current)
            assert "条件和分工" in latest_prompt(c, before_input=True)
            assert current not in str(worker.calls)
            assert c.robot.cached_turn(c.turn_id)["user_text"] == current
            item = next(e["item"] for e in reversed(c.socket.outbound)
                        if e["type"] == "conversation.item.create")
            assert item["content"][0]["text"] == current
            await reply(c, "好吧，算我的。")
            await c.director.job
            assert "好吧，算我的。" in str(worker.calls[-1])
            await rt.realtime_text("a", "其实我不想说请客了。")
            assert "条件和分工" not in latest_prompt(c, before_input=True)
            assert c.director.stats["used"] == 1
            await reply(c)
            await c.director.job
            rt.dispatch_room_event("room:roomv2:main-event", touch())
            await until(lambda: c.external_turn_id)
            assert "条件和分工" not in latest_prompt(c, before_input=True)
            assert c.director.stats["used"] == 2
            await reply(c)
            assert c.director.direction is c.director.cue is None
    asyncio.run(run())


def test_change_of_visitor_during_instruction_write_withdraws_sensor_plan(tmp_path, monkeypatch):
    async def run():
        dialogue_worker(monkeypatch)
        async with runtime(tmp_path, monkeypatch, "deep", "dialogue") as (rt, c, worker):
            view = {"count": 1, "names": ["小齐"]}
            rt.inner_life._view = lambda _: view
            await rt.realtime_text("a", "碰头时祝我好运。")
            await reply(c)
            await c.director.job
            assert c.director.cue
            send = c._send_instruction_update

            async def swap(*args, **kwargs):
                await send(*args, **kwargs)
                view["names"] = ["小唐"]

            monkeypatch.setattr(c, "_send_instruction_update", swap)
            rt.dispatch_room_event("room:roomv2:main-event", touch())
            await until(lambda: c.external_turn_id)
            item = next(e["item"] for e in reversed(c.socket.outbound)
                        if e["type"] == "conversation.item.create")
            assert "现在就说出" not in item["content"][0]["text"]
            assert c.director.stats["used"] == 0 and not c.director.history
            await reply(c)
    asyncio.run(run())


@pytest.mark.parametrize("preempt", [False, True])
def test_dialogue_waits_for_its_own_speaker_receipt_or_discards_it(tmp_path, monkeypatch, preempt):
    async def run():
        dialogue_worker(monkeypatch)
        async with runtime(tmp_path, monkeypatch, "quick", "dialogue") as (rt, c, worker):
            rt.inner_life._view = lambda _: {"count": 1, "names": ["小齐"]}
            director = c.director
            director.begin(audio=True, source="user", sensor=False, text="我喊开始你就倒数。")
            turn = dict(turn_id="first", turn_source="user", input_mode="audio", status="completed",
                        user_text="我喊开始你就倒数。", assistant_generated_text="未播出的尾巴",
                        playback_evidence_status="unknown")
            c.robot.turn_cache["first"] = turn
            with monkeypatch.context() as context:
                context.setattr(c, "speech", object())
                director.finish(turn)
            assert director.pending_speech == "first" and not director.job
            director.speaker_drained("earlier")
            await asyncio.sleep(0)
            assert not worker.calls
            director.speaker_drained("first")
            if preempt:
                director.speech_started()
            turn.update(playback_evidence_status="speaker_reported_drained",
                        assistant_spoken_text="好，我来倒数。")
            await asyncio.sleep(0)
            if preempt:
                assert director.pending_speech is None and not director.job
                assert not worker.calls
            else:
                await director.job
                assert "未播出的尾巴" not in str(worker.calls)
                assert "好，我来倒数。" in str(worker.calls)
                assert director.direction and not director.hint
                director.speaker_drained("first")
                await asyncio.sleep(0)
                assert len(worker.calls) == 1
    asyncio.run(run())


@pytest.mark.parametrize(("current", "early", "used"), [
    ("好，现在开始。", False, 1), ("其实我不想玩了。", False, 0), ("好，现在开始。", True, 0)])
def test_dialogue_audio_has_no_stale_direction_before_asr(tmp_path, monkeypatch, current, early, used):
    async def run():
        dialogue_worker(monkeypatch)
        async with runtime(tmp_path, monkeypatch, "quick", "dialogue") as (rt, c, worker):
            rt.inner_life._view = lambda _: {"count": 1, "names": ["小齐"]}
            c._create_turn("我喊开始你就倒数。", audio=True)
            await reply(c)
            await c.director.job
            assert c.director.direction and "条件和分工" not in latest_prompt(c)
            await c.handle({"type": "input_audio_buffer.speech_started", "item_id": "mic"},
                           c.robot.generation)
            if early:
                await c.handle({"type": "response.created", "response": {"id": "early"}}, c.robot.generation)
            await c.handle({"type": "conversation.item.input_audio_transcription.completed",
                            "item_id": "mic", "transcript": current}, c.robot.generation)
            assert c.director.stats["used"] == used
            if used:
                await until(lambda: "条件和分工" in latest_prompt(c))
            else:
                assert not c.director.hint
    asyncio.run(run())
