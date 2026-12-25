"""Demo safeguards: Realtime model auto-failover, TTS prewarm, P10 look recovery, and /api/preflight."""

import asyncio
from types import SimpleNamespace

from annie_core import RobotConfig
from annie_runtime import HarborRuntime
from annie_runtime.model_failover import (
    RealtimeModelFailover,
    default_fallback_model,
    is_quota_error,
    rewrite_model_url,
)
from annie_runtime.preflight import build_preflight_report
from annie_runtime.realtime import RealtimeRobot
from annie_web import create_app
from fastapi.testclient import TestClient


# ---- 1. Realtime model auto-failover state machine -----------------------------------
def test_model_failover_quota_downgrades_immediately_and_probes_back_when_idle():
    now = {"t": 100.0, "ms": 1_700_000_000_000}
    primary = "qwen-audio-3.1-realtime-plus"
    url = "wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen-audio-3.1-realtime-plus"
    fo = RealtimeModelFailover(
        primary, url, probe_seconds=180.0, max_probe_seconds=600.0,
        clock=lambda: now["t"], wall_clock=lambda: now["ms"],
    )
    assert fo.enabled and fo.fallback_model == "qwen-audio-3.1-realtime-flash"
    assert default_fallback_model("qwen-audio-3.1-realtime-flash") == primary  # since 12-25 flash is the primary
    assert default_fallback_model("qwen3-asr-flash-realtime") is None
    assert is_quota_error("ConnectionClosedError: 1007 Allocated quota exceeded")
    assert rewrite_model_url(url, "qwen-audio-3.1-realtime-flash").endswith(
        "model=qwen-audio-3.1-realtime-flash"
    )

    # Quota rejection immediately drops to flash.
    assert fo.on_error("RuntimeError: 1007 Allocated quota exceeded") == "degraded"
    assert fo.degraded is True
    assert fo.active_model == "qwen-audio-3.1-realtime-flash"
    assert fo.active_url.endswith("model=qwen-audio-3.1-realtime-flash")
    assert fo.reason == "quota_exceeded"

    # Flash connects cleanly -> stays degraded until idle probe succeeds.
    assert fo.on_connected() is None
    assert fo.degraded is True
    assert not fo.probe_due(idle_quiet_seconds=20.0)

    # After 180s idle, probe becomes due.
    now["t"] += 181.0
    assert not fo.probe_due(idle_quiet_seconds=5.0)  # recent conversation blocks probe
    assert fo.probe_due(idle_quiet_seconds=20.0)
    assert fo.begin_probe() is True
    assert fo.active_model == primary

    # Failed probe returns immediately to flash and doubles probe interval.
    assert fo.on_error("RuntimeError: 1007 Allocated quota exceeded") == "probe_failed"
    assert fo.active_model == "qwen-audio-3.1-realtime-flash"
    assert fo.current_probe_interval == 360.0
    assert fo.probe_failures == 1

    # Next probe after 360s succeeds -> recovered to plus.
    now["t"] += 361.0
    assert fo.probe_due(idle_quiet_seconds=30.0)
    assert fo.begin_probe() is True
    assert fo.on_connected() == "recovered"
    assert fo.degraded is False
    assert fo.active_model == primary
    assert fo.recovery_count == 1


def test_model_failover_downgrades_after_consecutive_connect_failures():
    fo = RealtimeModelFailover(
        "qwen-audio-3.1-realtime-plus",
        "wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen-audio-3.1-realtime-plus",
        consecutive_threshold=3,
    )
    assert fo.on_error("TimeoutError: handshake") is None
    assert fo.on_error("OSError: connection refused") is None
    assert fo.active_model == "qwen-audio-3.1-realtime-plus"
    assert fo.on_error("OSError: connection refused") == "degraded"
    assert fo.active_model == "qwen-audio-3.1-realtime-flash"
    assert fo.reason == "consecutive_connect_failures"


class QuotaThenFlashSocket:
    """First open rejects plus with 1007 quota error; flash succeeds and stays open."""

    opened_urls: list[str] = []

    def __init__(self, url: str, key: str):
        self.url = url
        self.key = key
        self.sent = []
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.closed = False

    async def open(self):
        self.opened_urls.append(self.url)
        if "realtime-plus" in self.url:
            raise RuntimeError("1007 Allocated quota exceeded")
        await self.inbox.put({"type": "session.created", "session": {"id": "sess-flash"}})

    async def send(self, event: dict):
        self.sent.append(event)
        if event.get("type") == "session.update":
            await self.inbox.put({
                "type": "session.updated",
                "session": {
                    **event["session"],
                    "id": "sess-flash",
                },
            })

    async def recv(self):
        return await self.inbox.get()

    async def close(self):
        self.closed = True


def test_realtime_robot_auto_downgrades_on_quota_and_prewarms_tts(tmp_path):
    async def run():
        QuotaThenFlashSocket.opened_urls.clear()
        runtime = HarborRuntime(
            [RobotConfig(robot_id="annie-a", room_id="roomv2", persona_id="annie")],
            tmp_path / "rt.db",
        )
        await runtime.start()
        try:
            robot = runtime.robots["annie-a"]
            client = RealtimeRobot(
                robot,
                url="wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen-audio-3.1-realtime-plus",
                key="test-key",
                model="qwen-audio-3.1-realtime-plus",
                socket_factory=QuotaThenFlashSocket,
            )
            prewarmed = {"count": 0}
            client.speech = SimpleNamespace(
                prewarm=lambda: prewarmed.__setitem__("count", prewarmed["count"] + 1),
                turn_id=None,
                snapshot=lambda: {"state": "idle"},
                output_active=lambda: False,
                cancel=lambda *_a, **_kw: asyncio.sleep(0),
                close=lambda: asyncio.sleep(0),
            )
            client.start()
            try:
                for _ in range(80):
                    if client.ready:
                        break
                    await asyncio.sleep(0.02)
                assert client.ready is True
                assert client.model == "qwen-audio-3.1-realtime-flash"
                assert client.failover.degraded is True
                snap = client.snapshot()
                assert snap["model"] == "qwen-audio-3.1-realtime-flash"
                assert snap["primary_model"] == "qwen-audio-3.1-realtime-plus"
                assert snap["model_degraded"] is True
                assert any(e["kind"] == "session.model_degraded" for e in client.events)
                assert prewarmed["count"] >= 1
                assert len(QuotaThenFlashSocket.opened_urls) == 2
            finally:
                await client.stop()
        finally:
            await runtime.close()

    asyncio.run(run())


# ---- 2. P10: Vision question carried during bystander speech is not swallowed --------
def test_p10_vision_question_resumes_after_bystander_invalid_or_ambient_speech(tmp_path):
    async def run():
        for mode in ("turn_invalid", "ambient"):
            runtime = HarborRuntime(
                [RobotConfig(robot_id="annie-a", room_id="roomv2", persona_id="annie")],
                tmp_path / f"p10_{mode}.db",
            )
            await runtime.start()
            try:
                robot = runtime.robots["annie-a"]
                client = RealtimeRobot(
                    robot,
                    url="wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen-audio-3.1-realtime-flash",
                    key="test-key",
                    model="qwen-audio-3.1-realtime-flash",
                )
                sent = []
                client.socket = SimpleNamespace(send=lambda ev: _record(sent, ev))
                client.ready = True
                client.addressee_enabled = False
                generation = robot.generation

                # Simulate an active look question deferred because a bystander started talking.
                client._create_turn("我手里拿的什么", audio=True, cause="test")
                turn_id = client.turn_id
                assert turn_id is not None
                client._vision_fresh = {"description": "你手里拿着一个蓝色保温杯", "at": 999999999.0}
                client._carry_refused_answer(
                    {"turn_id": turn_id, "text": "我手里拿的什么", "item_sent": False},
                    vision=True,
                )
                assert client.turn_id is None
                assert client._invalid_recovery and client._invalid_recovery["vision"] is True

                if mode == "turn_invalid":
                    client.speech_active = True
                    client._asr_draft = "旁边路人嘀咕一句"
                    await client.handle(
                        {"type": "input_audio_buffer.speech_stopped", "item_id": "item-side", "reason": "turn_invalid"},
                        generation,
                    )
                else:
                    client.speech_active = False
                    await client.handle(
                        {
                            "type": "conversation.item.ambient_audio_transcription.completed",
                            "item_id": "item-amb",
                            "transcript": "这是展厅的机器人吗",
                        },
                        generation,
                    )

                assert any(ev.get("type") == "response.create" for ev in sent), mode
                assert any(
                    ev.get("type") == "conversation.item.create"
                    and ev["item"]["content"][0]["text"] == "我手里拿的什么"
                    for ev in sent
                ), mode
                assert any(e["kind"] == "vision.intent.resumed" for e in client.events), mode
                assert client.turn_id is not None, mode
                assert client._vision_fresh and "蓝色保温杯" in client._vision_fresh["description"], mode
            finally:
                await runtime.close()

    asyncio.run(run())


async def _record(bucket, event):
    bucket.append(event)


# ---- 3. One-page demo preflight HTTP endpoint ----------------------------------------
def test_preflight_endpoint_reports_ready_and_degraded_model(tmp_path):
    runtime = HarborRuntime(
        [RobotConfig(robot_id="annie-a", room_id="roomv2", persona_id="annie")],
        tmp_path / "pf.db",
    )
    app = create_app(runtime, tmp_path)
    with TestClient(app) as client:
        res = client.get("/api/preflight")
        assert res.status_code == 200
        body = res.json()
        assert body["overall"] in {"ready", "degraded", "blocked"}
        assert isinstance(body["can_demo"], bool)
        assert body["summary"]
        assert len(body["robots"]) == 1
        assert body["robots"][0]["robot_id"] == "annie-a"
        keys = {item["key"] for item in body["robots"][0]["checks"]}
        assert {"realtime", "tts", "room_mic", "speaker", "viseme", "vision"} <= keys

        # Inject a degraded Realtime client and confirm preflight surfaces the warning.
        fake_rt = RealtimeRobot(
            runtime.robots["annie-a"],
            url="wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen-audio-3.1-realtime-plus",
            key="k",
            model="qwen-audio-3.1-realtime-plus",
        )
        fake_rt.failover.on_error("1007 Allocated quota exceeded")
        fake_rt.model = fake_rt.failover.active_model
        fake_rt.ready = True
        runtime.realtime["annie-a"] = fake_rt
        degraded = build_preflight_report(runtime)
        assert degraded["overall"] == "degraded"
        assert degraded["can_demo"] is True
        rt_check = next(c for c in degraded["robots"][0]["checks"] if c["key"] == "realtime")
        assert rt_check["status"] == "warn"
        assert "降级" in rt_check["summary"] and "3.1-realtime-flash" in rt_check["summary"]
