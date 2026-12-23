"""Phase 8A event facts and actual Realtime submission (fake provider, no device)."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from annie_brain.event_policy import EventPolicy
from annie_core import NormalizedEvent, RobotConfig
from annie_runtime import HarborRuntime
from annie_web import create_app

from tests.test_phase5 import FakeSocket


def touch(event_id="touch-1", *, sensor="head", level=1):
    return {"type": "robot_event", "data": {"event_type": "sensor.touch",
            "event_id": event_id, "source": "claimed-identity",
            "ttl_ms": 7000, "payload": {"id": sensor, "level": level}}}


def test_policy_context_dedupe_and_expiry():
    policy = EventPolicy()
    identity = {"chat_id": "x", "generation": 1}
    now = 1_000_000
    released = NormalizedEvent("sensor.pressure", {"level": 0}, ttl_ms=500)
    first = policy.route(released, robot_id="a", transport="verified:a",
                         identity=identity, now_ms=now)
    assert first["decision"] == "context_only"
    assert policy.snapshot(now)["facts"][0]["summary"]["level"] == 0
    assert not policy.snapshot(now + 501)["facts"]
    head = NormalizedEvent("sensor.touch", {"id": "head", "level": 1},
                           event_id="same", ttl_ms=1000)
    assert policy.route(head, robot_id="a", transport="verified:a",
                        identity=identity, now_ms=now)["decision"] == "need_response"
    repeat = policy.route(head, robot_id="a", transport="verified:a",
                          identity=identity, now_ms=now)
    assert repeat["reason"] == "duplicate_event_id"
    assert policy.route(NormalizedEvent("sensor.touch", {"id": "head", "level": 1},
                                        event_id="other"), robot_id="a", transport="verified:a",
                        identity=identity, now_ms=now)["reason"] == "sensor_held"
    assert policy.route(NormalizedEvent("sensor.touch", {"id": "arm", "level": 1}),
                        robot_id="a", transport="verified:a", identity=identity,
                        now_ms=now)["decision"] == "need_response"
    assert policy.route(NormalizedEvent("sensor.touch", {"id": "head", "level": 1},
                                        ts_ms=now-100, ttl_ms=50),
                        robot_id="a", transport="verified:a", identity=identity,
                        now_ms=now)["reason"] == "stale_or_invalid_time"
    assert len(policy.snapshot(now)["events"]) == 6


def test_event_realtime_isolation_and_waiting(tmp_path):
    async def exercise():
        FakeSocket.instances.clear()
        rt = HarborRuntime(
            [RobotConfig("a", room_id="roomv2"), RobotConfig("b", room_id="roomv3")],
            tmp_path / "rt.db", realtime_key="fake", realtime_socket_factory=FakeSocket,
        )
        rt.bind_input_source("room:roomv2:main-event", ["a"])
        rt.bind_input_source("room:roomv3:main-event", ["b"])
        await rt.start()
        try:
            for _ in range(100):
                if all(client.ready for client in rt.realtime.values()):
                    break
                await asyncio.sleep(.01)
            assert all(client.ready for client in rt.realtime.values())
            a, b = rt.realtime["a"], rt.realtime["b"]
            await a.handle({"type": "input_audio_buffer.speech_started",
                            "item_id": "talk-1"}, a.robot.generation)
            rt.dispatch_room_event("room:roomv2:main-event", touch())
            await asyncio.sleep(.02)
            rows = rt.external_events("a")["events"]
            assert rows[-1]["decision"] == "need_response"
            assert rows[-1]["status"] == "waiting"
            assert rows[-1]["reason"] == "sensor_preempting"
            assert a._sensor_audio_muted()
            assert any(x["type"] == "input_audio_buffer.append" for x in a.socket.outbound)
            assert not any(x["type"] == "response.create" for x in a.socket.outbound)
            assert not rt.external_events("b")["events"]
            await a.handle({"type": "input_audio_buffer.speech_stopped",
                            "item_id": "talk-1", "reason": "turn_invalid"}, a.robot.generation)
            for _ in range(100):
                if rows[-1]["status"] == "submitted_unknown":
                    break
                await asyncio.sleep(.01)
            assert rows[-1]["status"] == "submitted_unknown"
            assert rows[-1]["turn_id"] == a.turn_id
            assert sum(x["type"] == "response.create" for x in a.socket.outbound) == 1
            assert not any(x["type"] == "response.create" for x in b.socket.outbound)
            assert a.robot.cached_turn(a.turn_id)["user_text"] == ""
            assert a.robot.cached_turn(a.turn_id)["turn_source"] == "external"
            assert "非用户发言" in a.robot.cached_turn(a.turn_id)["external_prompt"]
            async def never_dispatch(*args, **kwargs):
                raise AssertionError("external event reached the motor")
            a.actions = SimpleNamespace(enabled=True, request=never_dispatch)
            await a._tool_call({"call_id": "external-motion", "name": "perform_action",
                                "arguments": json.dumps({"script_id": "agree_micro_nod"})})
            output = next(x for x in a.socket.outbound if x["type"] == "conversation.item.create"
                          and x["item"].get("call_id") == "external-motion")
            assert json.loads(output["item"]["output"])["reason"] == "external_event_no_motion"
            await a._tool_call({"call_id": "external-weather", "name": "get_weather",
                                "arguments": json.dumps({"city": "西安"})})
            weather_result = next(x for x in a.socket.outbound
                                  if x.get("item", {}).get("call_id") == "external-weather")
            assert json.loads(weather_result["item"]["output"])["reason"] == (
                "external_event_no_tools")
            a.actions = None
            rt.dispatch_room_event("room:roomv2:main-event", touch())
            await asyncio.sleep(.02)
            assert sum(x["type"] == "response.create" for x in a.socket.outbound) == 1
            assert rt.external_events("a")["events"][-1]["reason"] == "duplicate_event_id"
            # A claimed target in payload never overrides the verified Room binding.
            try:
                rt.dispatch_room_event("room:roomv2:main-event", touch("2"), target_robot_id="b")
            except Exception as exc:
                assert str(exc) == "target_not_bound"
            else:
                raise AssertionError("cross-room event accepted")
            app = create_app(rt, tmp_path)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get("/api/robots/a/external-events")
                assert response.status_code == 200
                assert response.json()["events"][-1]["reason"] == "duplicate_event_id"
                assert (await client.get("/api/robots/unknown/external-events")).status_code == 404
        finally:
            await rt.close()

    asyncio.run(exercise())


def test_radar_too_close_replies_once_then_cools_down(tmp_path):
    packet = {
        "type": "pressure", "sensor_type": "pressure", "id": 5,
        "name": "距离过近", "distance": 148.0,
        "from": "anonymous-04ad4b04", "room": "main",
    }

    async def exercise():
        FakeSocket.instances.clear()
        rt = HarborRuntime(
            [RobotConfig("a", room_id="roomv2")],
            tmp_path / "radar.db", realtime_key="fake",
            realtime_socket_factory=FakeSocket,
        )
        rt.bind_input_source("room:roomv2:main-event", ["a"])
        await rt.start()
        try:
            for _ in range(100):
                if rt.realtime["a"].ready:
                    break
                await asyncio.sleep(.01)
            assert rt.realtime["a"].ready
            rt.dispatch_room_event("room:roomv2:main-event", packet)
            rows = rt.external_events("a")["events"]
            for _ in range(100):
                if rows[-1]["status"] == "submitted_unknown":
                    break
                await asyncio.sleep(.01)
            assert rows[-1]["kind"] == "sensor.radar"
            assert rows[-1]["decision"] == "need_response"
            assert rows[-1]["status"] == "submitted_unknown"
            assert rows[-1]["summary"]["distance"] == 148.0
            client = rt.realtime["a"]
            assert sum(item["type"] == "response.create" for item in client.socket.outbound) == 1
            prompt = client.robot.cached_turn(client.turn_id)["external_prompt"]
            assert "离得很近" in prompt
            assert "当前的性格" in prompt
            assert "正在进行的对话" not in prompt and "不借机拉回之前的话题" in prompt
            assert "说你的反应" in prompt
            assert "请对方稍微退开" not in prompt
            assert "非用户发言" in prompt
            rt.dispatch_room_event("room:roomv2:main-event", packet)
            await asyncio.sleep(.02)
            assert rt.external_events("a")["events"][-1]["reason"] == "cooldown"
            assert sum(item["type"] == "response.create" for item in client.socket.outbound) == 1
        finally:
            await rt.close()

    asyncio.run(exercise())


def test_body_and_gas_sensors_reply_once_per_stimulus():
    policy = EventPolicy()
    now = 1_000_000

    def route(kind, payload, at):
        return policy.route(NormalizedEvent(kind, payload), robot_id="a",
                            transport="verified:a", identity={}, now_ms=at)

    press = route("sensor.pressure", {"id": 1, "name": "额头", "level": 1}, now)
    assert press["decision"] == "need_response"
    assert "轻轻碰了你的额头" in press["prompt"]
    assert "传感器" in press["prompt"] and "不执行物理动作" in press["prompt"]
    # Persona carries the reply; the prompt gives no reaction menu to copy.
    assert "当前的性格" in press["prompt"] and "对碰你的人说你的反应" in press["prompt"]
    assert "好奇" not in press["prompt"] and "喊轻点" not in press["prompt"]
    # Held at 1 Hz: one reply only, until release or a 3 s quiet gap.
    assert route("sensor.pressure", {"id": 1, "level": 3}, now + 1000)["reason"] == "sensor_held"
    assert route("sensor.pressure", {"id": 1, "level": 3}, now + 2000)["reason"] == "sensor_held"
    assert route("sensor.pressure", {"id": 2, "level": 2}, now + 2000)["decision"] == "need_response"
    assert route("sensor.pressure", {"id": 1, "level": 0}, now + 2500)["decision"] == "context_only"
    again = route("sensor.pressure", {"id": 1, "level": 5}, now + 2600)
    assert again["decision"] == "need_response" and "很用力按了你的额头" in again["prompt"]
    assert route("sensor.pressure", {"id": 1, "level": 5}, now + 5600)["decision"] == "need_response"
    shoulder = route("sensor.pressure", {"id": 4, "name": "肩膀拍打", "level": 1}, now)
    assert "轻轻拍了你的肩膀" in shoulder["prompt"]

    gas = route("sensor.gas", {"level": 1}, now)
    assert gas["decision"] == "need_response"
    assert "一股气味" in gas["prompt"] and "打火机" in gas["prompt"] and "不往吃的" in gas["prompt"]
    assert "当前的性格" in gas["prompt"] and "说你闻到之后的反应" in gas["prompt"]
    # A lingering smell is re-reported every 1-5 s: one reply until 10 s quiet.
    for at in (2000, 6000, 10_500, 15_000):
        assert route("sensor.gas", {"level": 1}, now + at)["reason"] == "sensor_held"
    assert route("sensor.gas", {"level": 1}, now + 25_000)["decision"] == "need_response"
    assert route("sensor.gas", {"level": 0}, now + 25_500)["decision"] == "context_only"
    assert route("sensor.gas", {"level": 1}, now + 25_600)["decision"] == "need_response"


def test_embedded_pressure_with_unsynced_clock_reaches_realtime(tmp_path):
    # Exact packet the embedded board sent: its ts is a month behind.
    packet = {
        "type": "pressure", "sensor_type": "pressure", "id": 1, "name": "额头",
        "adc": 751, "pressure": 39.9, "level": 1,
        "from": "anonymous-50c1a7b0", "ts": 1789623183684, "room": "main",
    }

    async def exercise():
        FakeSocket.instances.clear()
        rt = HarborRuntime(
            [RobotConfig("a", room_id="roomv2")],
            tmp_path / "pressure.db", realtime_key="fake",
            realtime_socket_factory=FakeSocket,
        )
        rt.bind_input_source("room:roomv2:main-event", ["a"])
        await rt.start()
        try:
            for _ in range(100):
                if rt.realtime["a"].ready:
                    break
                await asyncio.sleep(.01)
            assert rt.realtime["a"].ready
            rt.dispatch_room_event("room:roomv2:main-event", packet)
            rows = rt.external_events("a")["events"]
            for _ in range(100):
                if rows[-1]["status"] == "submitted_unknown":
                    break
                await asyncio.sleep(.01)
            assert rows[-1]["kind"] == "sensor.pressure"
            assert rows[-1]["decision"] == "need_response"
            assert rows[-1]["status"] == "submitted_unknown"
            client = rt.realtime["a"]
            prompt = client.robot.cached_turn(client.turn_id)["external_prompt"]
            assert "额头" in prompt and "非用户发言" in prompt
            rt.dispatch_room_event("room:roomv2:main-event", packet)
            await asyncio.sleep(.02)
            assert rt.external_events("a")["events"][-1]["reason"] == "sensor_held"
            assert sum(item["type"] == "response.create" for item in client.socket.outbound) == 1
            rt.dispatch_room_event("room:roomv2:main-event", {"type": "gas", "level": 1,
                                                              "ts": 1789623183684})
            assert rt.external_events("a")["events"][-1]["decision"] == "need_response"
        finally:
            await rt.close()

    asyncio.run(exercise())


async def _wait_for(predicate):
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(.005)


def _creates(client):
    return [event for event in client.socket.outbound if event["type"] == "response.create"]


@asynccontextmanager
async def _pressure_sent(tmp_path, *, during_item=False):
    FakeSocket.instances.clear()
    rt = HarborRuntime(
        [RobotConfig("annie-small", room_id="roomv4", wake_enabled=False)],
        tmp_path / "pressure-race.db", realtime_key="fake", realtime_socket_factory=FakeSocket,
        event_habituation={"enabled": True},
    )
    source = "room:roomv4:main-event"
    rt.bind_input_source(source, ["annie-small"])
    await rt.start()
    try:
        client = rt.realtime["annie-small"]
        await _wait_for(lambda: client.ready)
        if during_item:
            send = client.socket.send

            async def speak_during_send(event):
                await send(event)
                if event["type"] == "conversation.item.create":
                    client.socket.send = send
                    await client.handle({"type": "input_audio_buffer.speech_started",
                                         "item_id": "early"}, client.robot.generation)

            client.socket.send = speak_during_send
        rt.dispatch_room_event(source, {
            "type": "pressure", "sensor_type": "pressure", "id": 1, "name": "额头",
            "adc": 1, "pressure": 2.0, "level": 2, "room": "roomv4",
        })
        row = rt.external_events("annie-small")["events"][-1]
        if during_item:
            await _wait_for(lambda: row["reason"] == "sensor_preempting")
        else:
            await _wait_for(lambda: row["status"] == "submitted_unknown")
            assert len(_creates(client)) == 1
        yield rt, client, row
    finally:
        await rt.close()


def _speaking_error(event_id):
    error = {"code": "invalid_value", "message": "Cannot create response while user is speaking.",
             "param": "response.create"}
    if event_id:
        error["event_id"] = event_id
    return {"type": "error", "event_id": "server-error", "error": error}


def test_speech_during_pressure_item_send_defers_before_response_create(tmp_path):
    async def exercise():
        async with _pressure_sent(tmp_path, during_item=True) as (_, client, row):
            assert not _creates(client) and client.sensor_preempt_active()
            sent = client.socket.outbound
            prompt = next(e["item"] for e in sent if e["type"] == "conversation.item.create")
            assert {"type": "conversation.item.delete", "item_id": prompt["id"]} in sent
            assert any(e["type"] == "input_audio_buffer.append" for e in sent)
            await client.handle({"type": "input_audio_buffer.speech_stopped", "item_id": "early",
                                 "reason": "turn_invalid"}, client.robot.generation)
            await _wait_for(lambda: row["status"] == "submitted_unknown")
            assert len(_creates(client)) == 1
    asyncio.run(exercise())


async def _refuse_pressure(client, item_id, *, with_id=True):
    # 12-17 15:20:13.738 submit, .771 speech_started, .783 provider rejection.
    request_id = _creates(client)[-1].get("event_id")
    turn_id, socket, generation = client.turn_id, client.socket, client.robot.generation
    await client.handle({"type": "input_audio_buffer.speech_started", "item_id": item_id}, generation)
    await client.handle(_speaking_error(request_id if with_id else None), generation)
    assert request_id
    assert client.ready and client.socket is socket and not socket.closed
    assert client.turn_id is None and client.response_id is None
    assert client.speech_active and client.pending_audio_item_id == item_id
    prompts = [e["item"]["id"] for e in socket.outbound if e["type"] == "conversation.item.create"]
    deleted = [e["item_id"] for e in socket.outbound if e["type"] == "conversation.item.delete"]
    assert len(prompts) == len(_creates(client)) and deleted == prompts and item_id not in deleted
    refused = client.robot.cached_turn(turn_id)
    assert refused["status"] == "cancelled" and refused["cancel_source"] == "user_speaking"


@pytest.mark.parametrize("with_id", [True, False])
def test_pressure_refused_during_speech_retries_once_after_invalid_turn(tmp_path, with_id):
    async def exercise():
        async with _pressure_sent(tmp_path) as (rt, client, row):
            generation = client.robot.generation
            deadline = row["expires_at_ms"]
            await _refuse_pressure(client, "crowd", with_id=with_id)
            await _wait_for(lambda: row["status"] == "waiting")
            assert len(_creates(client)) == 1 and row["expires_at_ms"] == deadline
            await client.handle({"type": "input_audio_buffer.speech_stopped", "item_id": "crowd",
                                 "reason": "turn_invalid"}, generation)
            await _wait_for(lambda: row["status"] == "submitted_unknown")
            first, retry = _creates(client)
            assert retry["event_id"] != first["event_id"]
            assert client.turn_id == row["turn_id"]
            await client.handle({"type": "conversation.item.input_audio_transcription.completed",
                                 "item_id": "crowd", "transcript": "旁人聊天"}, generation)
            await client.handle({"type": "response.created", "response": {"id": "reply"}}, generation)
            await client.handle({"type": "response.text.delta", "response_id": "reply",
                                 "delta": "轻点呀！"}, generation)
            await client.handle({"type": "response.done",
                                 "response": {"id": "reply", "status": "completed"}}, generation)
            completed = [t for t in client.robot.turn_cache.values() if t["status"] == "completed"]
            assert len(completed) == 1 and completed[0]["turn_source"] == "external"
            assert completed[0]["user_text"] == "" and "额头" in completed[0]["external_prompt"]
            assert completed[0]["assistant_generated_text"] == "轻点呀！"
            policy = rt.events.policies["annie-small"]
            assert policy.habit[("body", "额头")]["count"] == len(policy.body_recent) == 1
            assert client.turn_id is None and not rt.events.pending["annie-small"]
    asyncio.run(exercise())


@pytest.mark.parametrize("late_final", [False, True])
def test_refused_pressure_never_becomes_the_next_users_words(tmp_path, late_final):
    async def exercise():
        async with _pressure_sent(tmp_path) as (_, client, row):
            generation = client.robot.generation
            await _refuse_pressure(client, "visitor")
            await client.handle({"type": "input_audio_buffer.speech_stopped",
                                 "item_id": "visitor"}, generation)
            final = {"type": "conversation.item.input_audio_transcription.completed",
                     "item_id": "visitor", "transcript": "你喜欢什么季节？"}
            if not late_final:
                await client.handle(final, generation)
            await client.handle({"type": "response.created", "response": {"id": "user-reply"}}, generation)
            await client.handle({"type": "response.text.delta", "response_id": "user-reply",
                                 "delta": "我喜欢春天。"}, generation)
            turn_id = client.turn_id
            await client.handle({"type": "response.done",
                                 "response": {"id": "user-reply", "status": "completed"}}, generation)
            await _wait_for(lambda: len(_creates(client)) == 2)
            if late_final:
                # Late final for the already-completed visitor utterance must not hijack the sensor turn.
                await client.handle(final, generation)
                assert client.robot.cached_turn(client.turn_id)["turn_source"] == "external"
            else:
                turn = client.robot.cached_turn(turn_id)
                assert turn["turn_source"] == "user" and turn["input_mode"] == "audio"
                assert turn["user_text"] == "你喜欢什么季节？" and turn["external_prompt"] is None
    asyncio.run(exercise())


@pytest.mark.parametrize("packet,expected_word", [
    ({"type": "pressure", "sensor_type": "pressure", "id": 1, "name": "额头", "level": 2, "room": "roomv4"}, "额头"),
    ({"type": "pressure", "sensor_type": "pressure", "id": 5, "name": "距离过近", "distance": 140.0, "room": "roomv4"}, "离得很近"),
])
def test_sensor_interrupts_robot_speaking_and_tts_immediately(tmp_path, packet, expected_word):
    async def exercise():
        FakeSocket.instances.clear()
        rt = HarborRuntime(
            [RobotConfig("annie-small", room_id="roomv4", wake_enabled=False)],
            tmp_path / "sensor-interrupt-robot.db", realtime_key="fake",
            realtime_socket_factory=FakeSocket,
        )
        source = "room:roomv4:main-event"
        rt.bind_input_source(source, ["annie-small"])
        await rt.start()
        try:
            client = rt.realtime["annie-small"]
            await _wait_for(lambda: client.ready)
            gen = client.robot.generation
            cancelled_speech = []

            class ActiveSpeech:
                turn_id = None

                def output_active(self):
                    return self.turn_id is not None

                async def feed(self, turn_id, _identity, _chunk):
                    self.turn_id = turn_id

                async def cancel(self, reason):
                    cancelled_speech.append(reason)
                    self.turn_id = None

                async def close(self):
                    pass

            client.speech = ActiveSpeech()
            client._create_turn("给我讲个长故事")
            old_turn = client.turn_id
            await client.handle({"type": "response.created", "response": {"id": "long-resp"}}, gen)
            await client.handle({"type": "response.text.delta", "response_id": "long-resp",
                                 "delta": "从前有一座很长的山"}, gen)
            assert client.speech.output_active()

            rt.dispatch_room_event(source, packet)
            row = rt.external_events("annie-small")["events"][-1]
            await _wait_for(lambda: row["reason"] == "sensor_preempting")
            assert cancelled_speech == ["sensor_interrupt"]
            assert client.robot.cached_turn(old_turn)["status"] == "cancelled"
            assert client.robot.cached_turn(old_turn)["cancel_source"] == "sensor_interrupt"
            assert any(e["type"] == "response.cancel" for e in client.socket.outbound)
            assert not client.speech.output_active()

            await client.handle({"type": "response.done",
                                 "response": {"id": "long-resp", "status": "cancelled",
                                              "output": [{"id": "out-old", "type": "message",
                                                          "role": "assistant"}]}}, gen)
            await _wait_for(lambda: row["status"] == "submitted_unknown")
            assert len(_creates(client)) == 1
            assert expected_word in client.robot.cached_turn(client.turn_id)["external_prompt"]
            await client.handle({"type": "response.created", "response": {"id": "sensor-resp"}}, gen)
            assert not client._sensor_audio_muted()
        finally:
            await rt.close()
    asyncio.run(exercise())


def test_sensor_preempts_human_speech_and_suppresses_speculative_reply(tmp_path):
    async def exercise():
        FakeSocket.instances.clear()
        rt = HarborRuntime(
            [RobotConfig("annie-small", room_id="roomv4", wake_enabled=False)],
            tmp_path / "sensor-preempt-human.db", realtime_key="fake",
            realtime_socket_factory=FakeSocket,
        )
        source = "room:roomv4:main-event"
        rt.bind_input_source(source, ["annie-small"])
        await rt.start()
        try:
            client = rt.realtime["annie-small"]
            await _wait_for(lambda: client.ready)
            gen = client.robot.generation
            await client.handle({"type": "input_audio_buffer.speech_started",
                                 "item_id": "human-1"}, gen)
            rt.dispatch_room_event(source, {
                "type": "pressure", "sensor_type": "pressure", "id": 5,
                "name": "距离过近", "distance": 120.0, "room": "roomv4",
            })
            row = rt.external_events("annie-small")["events"][-1]
            await _wait_for(lambda: row["reason"] == "sensor_preempting")
            await _wait_for(lambda: sum(e["type"] == "input_audio_buffer.append"
                                        for e in client.socket.outbound) >= 1)
            assert client._sensor_audio_muted()
            # Cloud emits valid speech_stopped + speculative response for cut-off human speech.
            await client.handle({"type": "input_audio_buffer.speech_stopped",
                                 "item_id": "human-1"}, gen)
            await client.handle({"type": "response.created",
                                 "response": {"id": "spec-resp"}}, gen)
            await client.handle({"type": "response.text.delta", "response_id": "spec-resp",
                                 "delta": "不该播出的抢答"}, gen)
            await client.handle({"type": "conversation.item.input_audio_transcription.completed",
                                 "item_id": "human-1", "transcript": "大家看我靠近她"}, gen)
            assert client.turn_id is None  # speculative reply completely suppressed
            assert any(e["type"] == "response.cancel" for e in client.socket.outbound)
            await client.handle({"type": "response.done",
                                 "response": {"id": "spec-resp", "status": "cancelled",
                                              "output": [{"id": "spec-out", "type": "message",
                                                          "role": "assistant"}]}}, gen)
            await _wait_for(lambda: row["status"] == "submitted_unknown")
            deleted = {e["item_id"] for e in client.socket.outbound
                       if e["type"] == "conversation.item.delete"}
            assert {"human-1", "spec-out"}.issubset(deleted)
            assert len(_creates(client)) == 1
            assert "离得很近" in client.robot.cached_turn(client.turn_id)["external_prompt"]
            await client.handle({"type": "response.created", "response": {"id": "radar-resp"}}, gen)
            assert not client._sensor_audio_muted()
        finally:
            await rt.close()
    asyncio.run(exercise())


def test_sensor_jumps_ahead_of_queued_non_sensor_event(tmp_path):
    async def exercise():
        FakeSocket.instances.clear()
        rt = HarborRuntime(
            [RobotConfig("annie-small", room_id="roomv4", wake_enabled=False)],
            tmp_path / "sensor-priority-queue.db", realtime_key="fake",
            realtime_socket_factory=FakeSocket,
        )
        source = "room:roomv4:main-event"
        rt.bind_input_source(source, ["annie-small"])
        await rt.start()
        try:
            client = rt.realtime["annie-small"]
            await _wait_for(lambda: client.ready)
            # Conversation just happened, so greeting waits for quiet (20s).
            client._last_conversation_activity_t = time.monotonic()
            greet = rt.events.route(
                "annie-small",
                NormalizedEvent("vision.known_arrival", {"id": "p1", "name": "张三"}, ttl_ms=10_000),
                "room:roomv4:visualllm",
            )
            await _wait_for(lambda: greet["reason"] == "conversation_active")
            rt.dispatch_room_event(source, {
                "type": "pressure", "sensor_type": "pressure", "id": 1,
                "name": "额头", "level": 2, "room": "roomv4",
            })
            sensor_row = rt.external_events("annie-small")["events"][-1]
            await _wait_for(lambda: sensor_row["status"] == "submitted_unknown")
            assert greet["status"] == "waiting"  # greeting stayed politely queued behind
            assert "额头" in client.robot.cached_turn(client.turn_id)["external_prompt"]
        finally:
            await rt.close()
    asyncio.run(exercise())


@pytest.mark.parametrize("outcome", ["expired", "session_changed", "refused_again", "cancel"])
def test_refused_pressure_does_not_loop_or_charge_a_missed_reply(tmp_path, outcome):
    async def exercise():
        async with _pressure_sent(tmp_path) as (rt, client, row):
            await _refuse_pressure(client, "first")
            await _wait_for(lambda: row["status"] == "waiting")
            if outcome == "expired":
                row["expires_at_ms"] = 0
                rt.events.wake("annie-small")
                await _wait_for(lambda: row["status"] == "expired")
            elif outcome == "session_changed":
                await rt.switch_session("annie-small", chat_id="new", persona_id="annie")
                await _wait_for(lambda: row["reason"] == "session_changed")
            elif outcome == "cancel":
                await rt.cancel("annie-small")
                await _wait_for(lambda: client.ready)
                assert row["reason"] == "user_cancel"
            else:
                generation = client.robot.generation
                await client.handle({"type": "input_audio_buffer.speech_stopped",
                                     "item_id": "first", "reason": "turn_invalid"}, generation)
                await _wait_for(lambda: len(_creates(client)) == 2)
                await _refuse_pressure(client, "second")
                await client.handle({"type": "input_audio_buffer.speech_stopped",
                                     "item_id": "second", "reason": "turn_invalid"}, generation)
            policy = rt.events.policies["annie-small"]
            await _wait_for(lambda: not policy.habit and not policy.body_recent)
            assert not rt.events.pending["annie-small"]
            requests = [e for s in FakeSocket.instances for e in s.outbound if e["type"] == "response.create"]
            assert len(requests) == (2 if outcome == "refused_again" else 1)
    asyncio.run(exercise())


def test_pressure_does_not_mask_unrelated_realtime_errors(tmp_path):
    async def exercise():
        async with _pressure_sent(tmp_path) as (_, client, row):
            generation = client.robot.generation
            with pytest.raises(RuntimeError, match="while user is speaking"):
                await client.handle(_speaking_error("other-request"), generation)
            unrelated = _speaking_error(_creates(client)[0]["event_id"])
            unrelated["error"]["message"] = "bad input"
            with pytest.raises(RuntimeError, match="bad input"):
                await client.handle(unrelated, generation)
            assert client.turn_id == row["turn_id"] and len(_creates(client)) == 1
    asyncio.run(exercise())


def test_policy_bounded_and_no_raw_vision():
    policy = EventPolicy()
    for i in range(90):
        policy.route(NormalizedEvent("vision.face", {"id": str(i),
            "tracks": [{"image": "secret", "expression": "中性"}]}),
            robot_id="a", transport="visualdata", identity={}, now_ms=1000)
    data = policy.snapshot(1000)
    assert len(data["events"]) == 80
    assert len(data["facts"]) == 64
    assert "secret" not in str(data)
