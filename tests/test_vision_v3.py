"""Vision V3 for the 3D face: what is received, passed on, and what happens when V3 goes away.

Message shapes are those of robot_vision_v3 ef96964 (docs/PROTOCOL_V3.md) and 《大脑接入 Vision V3》.
"""

import asyncio
import json
from pathlib import Path

import tomllib
from annie_adapters.vision_v3 import VisionV3Client, for_face
from annie_core import RobotConfig
from annie_runtime import HarborRuntime
from annie_runtime.__main__ import vision_v3_clients
from annie_web import create_app
from fastapi.testclient import TestClient
from websockets.asyncio.server import serve

ROOT = Path(__file__).resolve().parents[1]
PERSON = {"person_id": "person_1", "name": None, "label": "中间的人", "identity_state": "unknown",
          "distance_m": 1.25, "held_objects": ["cup"], "facing_robot": True, "lip_speaking": False,
          "is_waving": False, "liveness_ok": True}
SUMMARY = {"type": "gaze_summary", "robot_id": "annie-a", "frame_id": 7, "source": "frame",
           "gaze_target": {"target_person_id": "person_1", "mode": "ambient", "reason": "ambient_retained"},
           "people_count": 1, "people": [PERSON], "events": ["person_entered:person_1"]}
FEEDBACK = {"type": "vision_feedback", "robot_id": "annie-a", "source": "asr", "feedback": {
    "trigger": "asr", "status": "ok", "semantic_answer": "杯子是浅蓝色的。",
    "scene_summary": "中间穿黑衣服的人坐在桌前。", "emotion": "happy", "emotion_intensity": "strong"}}


async def until(check, seconds=5):
    async with asyncio.timeout(seconds):
        while not check():
            await asyncio.sleep(0.01)


def test_only_what_the_face_needs_is_passed_on():
    seen = for_face(SUMMARY)
    assert seen["people"][0]["label"] == "中间的人" and seen["events"] == ["person_entered:person_1"]
    assert seen["gaze_target"] == {"target_person_id": "person_1"}
    look = for_face(FEEDBACK)
    assert look == {"type": "vision_feedback", "feedback": {
        "status": "ok", "emotion": "happy", "emotion_intensity": "strong"}}
    assert "黑衣服" not in json.dumps([seen, look], ensure_ascii=False)
    assert for_face({"type": "session_state"}) is None
    assert for_face({"type": "gaze_summary", "people": None}) is None


def test_it_connects_with_the_token_reconnects_and_never_trusts_a_silent_line():
    async def run():
        requests, sockets = [], []

        async def v3(socket):
            requests.append((socket.request.path, socket.request.headers.get("Authorization")))
            sockets.append(socket)
            for message in ({"type": "session_state"}, "not json", [1], {**SUMMARY, "robot_id": "annie-b"},
                            SUMMARY, FEEDBACK):
                await socket.send(message if isinstance(message, str) else json.dumps(message))
            await socket.wait_closed()

        now = [100.0]
        async with serve(v3, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            eyes = VisionV3Client(f"ws://127.0.0.1:{port}/", "annie-a", token="t0ken",
                                  retry_seconds=(0.01,), clock=lambda: now[0])
            queue = eyes.subscribe()
            assert queue.empty() and not eyes.visible()
            eyes.start()
            try:
                await until(lambda: queue.qsize() == 2)
                assert [queue.get_nowait()["type"] for _ in range(2)] == ["gaze_summary", "vision_feedback"]
                assert requests == [("/ws/v3/brain/annie-a?gaze_summary_hz=5", "Bearer t0ken")]
                assert eyes.visible() and eyes.snapshot() == {
                    "connected": True, "visible": True, "messages": 2, "error": None}
                late = eyes.subscribe()
                assert late.get_nowait()["type"] == "gaze_summary", "a page opened later sees who is there"
                now[0] += 6
                assert eyes.snapshot()["connected"] and not eyes.visible(), "camera gone, line still up"
                assert eyes.subscribe().empty()
                eyes.unsubscribe(late)
                await sockets[0].close()
                await until(lambda: len(requests) == 2 and queue.qsize() == 2)
                assert eyes.visible() and late.empty()
                for _ in range(40):
                    eyes._receive(json.dumps(SUMMARY))
                assert queue.qsize() == 16, "a page that does not read never grows the queue"
            finally:
                await eyes.close()
            assert not eyes.connected
        dead = VisionV3Client(f"ws://127.0.0.1:{port}", "annie-a", retry_seconds=(0.01,))
        dead.start()
        await until(lambda: dead.error)
        await dead.close()

    asyncio.run(run())


def test_the_switch_the_address_and_the_page(tmp_path):
    vision = tomllib.loads((ROOT / "config/runtime_defaults.toml").read_text(encoding="utf-8"))["vision"]
    assert vision["v3"]["enabled"] is False
    url = {"ANNIE_VISION_V3_URL": "ws://v3:8780"}
    assert vision_v3_clients(vision, url, ["annie-a"]) == {}
    assert vision_v3_clients(vision, {"ANNIE_VISION_V3_ENABLED": "1"}, ["annie-a"]) == {}
    clients = vision_v3_clients(vision, {**url, "ANNIE_VISION_V3_ENABLED": "1"}, ["annie-a", "annie-b"])
    assert list(clients) == ["annie-a", "annie-b"]
    assert clients["annie-b"].url == "ws://v3:8780/ws/v3/brain/annie-b?gaze_summary_hz=5"
    assert clients["annie-b"].headers is None

    robots = [RobotConfig(robot_id="annie-a", room_id="roomv2"), RobotConfig(robot_id="annie-b", room_id="roomv3")]
    eyes = clients["annie-a"]
    eyes.start = lambda: None  # no server in this test
    runtime = HarborRuntime(robots, tmp_path / "v3.db", vision_v3={"annie-a": eyes})
    with TestClient(create_app(runtime, tmp_path)) as client:
        assert client.get("/health").json()["face_preview"]["vision_v3"] is True
        assert client.get("/health").json()["vision_v3"]["annie-a"]["connected"] is False
        assert client.get("/api/robots/annie-b/face-preview/vision").status_code == 404
        assert client.get("/api/robots/nobody/face-preview/vision").status_code == 404


def test_the_page_receives_what_v3_sends(tmp_path):
    async def run():
        eyes = VisionV3Client("ws://v3:8780", "annie-a")
        runtime = HarborRuntime([RobotConfig(robot_id="annie-a", room_id="roomv2")], tmp_path / "s.db",
                                vision_v3={"annie-a": eyes})
        route = next(r for r in create_app(runtime, tmp_path).routes
                     if getattr(r, "path", "").endswith("/face-preview/vision"))
        response = await route.endpoint("annie-a")
        assert response.media_type == "text/event-stream"
        body = response.body_iterator
        first = asyncio.ensure_future(anext(body))
        await until(lambda: eyes.listeners)
        eyes._receive(json.dumps(FEEDBACK))
        line = await first
        assert line.startswith("data: ") and line.endswith("\n\n")
        assert json.loads(line[6:])["feedback"]["emotion"] == "happy"
        await body.aclose()
        assert not eyes.listeners, "closing the page ends its subscription"

    asyncio.run(run())
