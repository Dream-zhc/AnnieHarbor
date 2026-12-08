"""Facial emotion perception, brain output deliberation, display wire format, and Web API tests."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from annie_adapters import RoomServerConfig
from tests.test_phase5 import FakeSocket
from annie_brain.face_emotion import (
    apply_output_policy,
    build_emotion_speech_prompt,
    candidate_actions,
    face_emotion_questions,
    fallback_brain_plan,
    normalize_emotion,
    parse_brain_plan,
    parse_decision_answers,
    sanitize_text_for_display,
)
from annie_core import RobotConfig
from annie_runtime import HarborRuntime
from annie_runtime.display import build_display_message
from annie_runtime.room_monitor import RoomMonitor
from annie_web import create_app
from fastapi.testclient import TestClient


class FakeClock:
    def __init__(self, start=100.0):
        self.now = start

    def __call__(self):
        return self.now


class FakeFrames:
    def __init__(self, jpeg=b"\xff\xd8\xff\xd9", age_ms=120, room_name="robot-test"):
        self.jpeg = jpeg
        self.age_ms = age_ms
        self.room_name = room_name
        self.max_age_ms = 3000
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    async def close(self):
        self.closed = True

    def frame_age_ms(self):
        return self.age_ms

    async def latest_jpeg(self):
        return (self.jpeg, self.age_ms) if self.jpeg else None

    def snapshot(self):
        return {"status": "connected", "room": self.room_name, "source": "camera-a",
                "frames": 12, "frame_age_ms": self.age_ms, "max_age_ms": self.max_age_ms}


class FakeDecisionClient:
    def __init__(self, answers=None, *, fail=False):
        self.answers = answers
        self.fail = fail
        self.calls = []
        self.model = "d3-NVFP4"

    async def ask(self, state, questions, *, timeout=None, images=None):
        self.calls.append({"state": state, "questions": questions, "images": images})
        if self.fail:
            raise RuntimeError("d3 offline")
        return dict(self.answers)

    async def close(self):
        return None


class FakeD3Route:
    def __init__(self, client, *, ready=True):
        self.client = client
        self.model = client.model
        self.ready = ready
        self.status = "ready" if ready else "down"
        self.failures = 0
        self.expression_threshold = 0.7

    def start(self):
        return None

    def failed(self, error):
        self.failures += 1
        self.ready = False
        self.status = "down"

    def snapshot(self):
        return {"model": self.model, "status": self.status, "ready": self.ready,
                "error": None, "checked_ms": 1, "failures": self.failures,
                "expression_threshold": self.expression_threshold}

    async def close(self):
        return None


class FakeBrainLlm:
    def __init__(self, response=None, *, fail=False, model="qwen3.8-flash"):
        self.response = response
        self.fail = fail
        self.model = model
        self.calls = []

    async def complete(self, system, user, *, max_tokens=240):
        self.calls.append({"system": system, "user": user, "max_tokens": max_tokens})
        if self.fail:
            raise RuntimeError("llm timeout")
        return self.response

    async def close(self):
        return None


class RecordingPublisher:
    def __init__(self, *_args, **kwargs):
        self.channel = kwargs.get("channel")
        self.messages = []

    async def open(self):
        return None

    async def publish(self, message):
        self.messages.append(message)

    async def publish_if(self, message, permitted):
        if not permitted():
            return False
        self.messages.append(message)
        return True

    async def close(self):
        return None


def _room_config():
    names = ("main", "tts", "mic", "visualdata", "vision", "sam", "visualllm", "voice", "display")
    channels = {name: "reb_" + name for name in names}
    root = "ws://127.0.0.1:9/robot"
    return RoomServerConfig(
        base_url=root + "/roomv2", room_root=root, channels=channels,
        default_urls={name: f"{root}/roomv2/{channels[name]}" for name in channels},
    )


class BrainPolicyTests(unittest.TestCase):
    def test_emotion_normalization_and_display_privacy(self):
        self.assertEqual(normalize_emotion("微笑"), "happy")
        self.assertEqual(normalize_emotion("打哈欠疲惫"), "tired")
        self.assertEqual(normalize_emotion("厌恶"), "annoyed")
        self.assertEqual(normalize_emotion("中性"), "neutral")
        cleaned = sanitize_text_for_display("看到张三嘴角带着笑，张三心情很好。", ["张三"])
        self.assertNotIn("张三", cleaned)
        self.assertIn("面前这位朋友", cleaned)

    def test_decision_questions_and_parser(self):
        actions = candidate_actions(["wink_left", "agree_micro_nod"], {
            "wink_left": {"name": "左眼 Wink", "description": "俏皮眨眼"},
            "agree_micro_nod": {"name": "附和小点头", "description": "点头"},
        })
        questions = face_emotion_questions(has_image=True, actions=actions)
        self.assertIn("附图", questions["emotion"]["instructions"])
        self.assertIn("action_script", questions)
        parsed = parse_decision_answers({
            "emotion": {"choice": "happy", "confidence": 0.91},
            "intensity": {"choice": "moderate"},
            "output_mode": {"choice": "speech_and_action"},
            "action_script": {"choice": "wink_left"},
        }, allowed_actions=("wink_left",))
        self.assertEqual(parsed["emotion"], "happy")
        self.assertEqual(parsed["confidence"], 0.91)
        self.assertEqual(parsed["output_mode"], "speech_and_action")
        self.assertEqual(parsed["action_script"], "wink_left")

    def test_brain_llm_json_parse_and_policy_gates(self):
        raw = json.dumps({
            "emotion": "happy",
            "emotion_label": "开心放松",
            "intensity": "moderate",
            "perception_text": "看到你嘴角一直带着笑，整个人特别放松，心情应该挺好的。",
            "thinking_text": "对方心情这么好，我先眨下眼再开口打个轻松的招呼。",
            "output_mode": "speech_and_action",
            "action_script": "wink_left",
            "expression": "喜",
            "sound_cue": None,
            "speech_intent": "笑着顺口搭一句",
            "output_text": "选择【言语 + 动作】：做左眼 Wink 并笑着搭一句。",
        }, ensure_ascii=False)
        plan = parse_brain_plan(raw, allowed_actions=("wink_left", "agree_micro_nod"))
        self.assertIsNotNone(plan)
        self.assertEqual(plan["output_mode"], "speech_and_action")

        # When actively talking, downgrade speech_and_action -> action only so user is not interrupted.
        busy_gated = apply_output_policy(
            plan, allowed_actions=("wink_left",), catalog={"wink_left": {"name": "左眼 Wink"}},
            actions_enabled=True, can_voice=True, busy_talking=True, sleep_quiet=False,
            voice_cooldown=False, action_cooldown=False, confidence=0.88,
        )
        self.assertEqual(busy_gated["output_mode"], "action")
        self.assertEqual(busy_gated["channels"], ["action"])
        self.assertEqual(busy_gated["gate_reason"], "busy_talking")

        # When dismissed to sleep, stay quiet (observe).
        sleep_gated = apply_output_policy(
            plan, allowed_actions=("wink_left",), catalog={"wink_left": {"name": "左眼 Wink"}},
            actions_enabled=True, can_voice=True, busy_talking=False, sleep_quiet=True,
            voice_cooldown=False, action_cooldown=False, confidence=0.88,
        )
        self.assertEqual(sleep_gated["output_mode"], "observe")
        self.assertEqual(sleep_gated["channels"], [])
        self.assertEqual(sleep_gated["gate_reason"], "sleep_quiet")

        # Sound vs speech prompts
        sound_prompt = build_emotion_speech_prompt(
            emotion_label="好奇期待", perception_text="你眼神亮亮的", mode="sound", sound_cue="嗯？",
        )
        self.assertIn("2到6个字", sound_prompt)
        speech_prompt = build_emotion_speech_prompt(
            emotion_label="开心微笑", perception_text="你笑得很开心", mode="speech",
            speech_intent="顺着好心情聊一句",
        )
        self.assertIn("不要说“我看到你表情是XX”", speech_prompt)

    def test_fallback_plan_and_display_wire_format(self):
        plan = fallback_brain_plan(
            emotion="tired", intensity="strong", subject_label="张三",
            person_action="打哈欠", allowed_actions=("sigh_droop",),
            catalog={"sigh_droop": {"name": "叹气低头"}},
        )
        self.assertEqual(plan["emotion"], "tired")
        self.assertEqual(plan["action_script"], "sigh_droop")
        self.assertIn("张三", plan["perception_text"])

        perceived = build_display_message("emotion.perceived", {
            "ts_ms": 1234, "cycle_id": "c1", "person_present": True, "people_count": 1,
            "subject": "张三", "display_subject": "面前这位朋友",
            "emotion": "tired", "emotion_label": "疲惫困倦", "emoji": "😪",
            "intensity": "strong", "intensity_label": "强烈", "confidence": 0.82,
            "perception_text": "看张三有点困", "display_perception_text": "看面前这位朋友有点困",
            "source": "observations_v1", "has_image": True, "model": "d3-NVFP4", "latency_ms": 210,
            "chat_id": "private-chat", "persona_id": "annie",
        }, "annie-a", "roomv2")
        self.assertEqual(perceived["type"], "display.event")
        self.assertEqual(perceived["description"], "大脑情绪感知")
        self.assertEqual(perceived["data"]["event"], "emotion.perceived")
        self.assertEqual(perceived["data"]["subject"], "面前这位朋友")
        self.assertEqual(perceived["data"]["perception_text"], "看面前这位朋友有点困")
        self.assertNotIn("chat_id", perceived["data"])

        output = build_display_message("emotion.output", {
            "ts_ms": 1235, "cycle_id": "c1", "stage": "completed",
            "emotion": "tired", "emotion_label": "疲惫困倦", "emoji": "😪",
            "display_perception_text": "看面前这位朋友有点困",
            "display_thinking_text": "看对方累了，轻声提醒休息一下。",
            "output_mode": "speech_and_action", "output_mode_label": "言语 + 动作",
            "channels": ["speech", "action"],
            "display_output_text": "选择【言语 + 动作】：做叹气低头并轻声关心。",
            "action_script": "sigh_droop", "action_name": "叹气低头",
            "action_status": "published_unknown", "expression": "哀",
            "speech_text": "忙了一阵了吧，先歇口气喝口水。", "speech_status": "completed",
            "turn_id": "turn-1", "model": "d3-NVFP4 + qwen3.8-flash", "latency_ms": 480,
        }, "annie-a", "roomv2")
        self.assertEqual(output["data"]["event"], "emotion.output")
        self.assertEqual(output["data"]["speech_text"], "忙了一阵了吧，先歇口气喝口水。")
        self.assertEqual(output["data"]["channels"], ["speech", "action"])


class RoomMonitorEmotionSceneTests(unittest.TestCase):
    def test_room_monitor_exposes_raw_and_visualdata_face_expressions(self):
        clock = FakeClock()
        monitor = RoomMonitor("roomv2", clock=clock)
        self.assertIsNone(monitor.emotion_scene())

        # visualdata face track alone works
        clock.now += 1
        self.assertTrue(monitor.on_face_perception({
            "type": "vision.perception", "kind": "face",
            "tracks": [{"name": "person_1", "expression": "微笑"}],
        }))
        scene = monitor.emotion_scene()
        self.assertTrue(scene["person_present"])
        self.assertEqual(scene["source"], "visualdata_face")
        self.assertEqual(scene["raw_expression"], "微笑")

        # observations v1 takes precedence and preserves raw non-positive expressions for emotion brain
        clock.now += 1
        monitor.on_visual({
            "type": "visualllm",
            "description": "画面里一位朋友皱着眉看屏幕",
            "observations": {
                "version": 1, "people_count": 1, "looking_at": "p1",
                "people": [{
                    "subject_id": "p1", "label": "张三", "name": "张三", "known": True,
                    "identity_confidence": 0.65, "is_gaze_target": True,
                    "position": {"text": "在我面前"}, "action": "看电脑",
                    "action_detail": "皱眉盯着电脑屏幕", "expression": "疲惫",
                }],
            },
        })
        scene2 = monitor.emotion_scene()
        self.assertTrue(scene2["person_present"])
        self.assertEqual(scene2["source"], "observations_v1")
        self.assertEqual(scene2["raw_expression"], "疲惫")
        self.assertEqual(scene2["person_action"], "皱眉盯着电脑屏幕")


class FaceEmotionRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[1] / "var", prefix="face-emotion-",
        )
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    async def test_two_stage_d3_image_plus_llm_executes_action_speech_and_display(self):
        publishers = []

        def make_pub(*args, **kwargs):
            pub = RecordingPublisher(*args, **kwargs)
            publishers.append(pub)
            return pub

        d3_client = FakeDecisionClient({
            "emotion": {"choice": "happy", "confidence": 0.92},
            "intensity": {"choice": "moderate"},
            "output_mode": {"choice": "speech_and_action"},
            "action_script": {"choice": "wink_left"},
        })
        d3_route = FakeD3Route(d3_client, ready=True)
        brain_llm = FakeBrainLlm(json.dumps({
            "emotion": "happy",
            "emotion_label": "开心微笑",
            "intensity": "moderate",
            "perception_text": "看到张三嘴角一直扬着，整个人特别放松，心情应该很不错。",
            "thinking_text": "看张三这么开心，现在周围也挺安静，我先眨下眼再笑着搭一句。",
            "output_mode": "speech_and_action",
            "action_script": "wink_left",
            "expression": "喜",
            "sound_cue": None,
            "speech_intent": "笑着打招呼问是不是遇到好事了",
            "output_text": "选择【言语 + 动作】：做「左眼 Wink」并顺着好心情笑着搭一句。",
        }, ensure_ascii=False))
        frames = FakeFrames()
        catalog = Path(__file__).resolve().parents[1] / "config/action_scripts.json"
        runtime = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2"), RobotConfig("annie-b", room_id="roomv3")],
            self.tmp / "fe.db",
            _room_config(),
            realtime_key="test-key",
            realtime_socket_factory=FakeSocket,
            tts_voice="fake-voice",
            room_tts_factory=make_pub,
            room_action_factory=make_pub,
            action_catalog=catalog,
            actions_enabled=True,
            action_allowlist=("wink_left", "agree_micro_nod"),
            d3_route=d3_route,
            camera_frames={"annie-a": frames},
            face_emotion_options={"enabled": True, "speech_quiet_seconds": 0},
            face_emotion_llm=brain_llm,
        )
        await runtime.start()
        try:
            # Wait for FakeSocket to establish the Realtime session cleanly.
            client_a = runtime.realtime["annie-a"]
            for _ in range(50):
                if client_a.ready:
                    break
                await asyncio.sleep(0.01)
            self.assertTrue(client_a.ready)
            submitted = []

            async def fake_submit(text, *, source="user", expected_identity=None,
                                  text_only=False, listen_after=False):
                submitted.append({"text": text, "source": source, "listen_after": listen_after})
                return {"turn_id": "turn-emo-1"}

            client_a.submit_text = fake_submit
            client_a._last_conversation_activity_t = -1e9

            # Feed two observations so Zhang San's name settles.
            for _ in range(2):
                runtime.room_monitors["annie-a"].on_visual({
                    "type": "visualllm",
                    "description": "张三微笑着看着机器人",
                    "observations": {
                        "version": 1, "people_count": 1, "looking_at": "p1",
                        "people": [{
                            "subject_id": "p1", "label": "张三", "name": "张三", "known": True,
                            "identity_confidence": 0.7, "is_gaze_target": True,
                            "position": {"text": "在我面前"}, "action": "看着我", "expression": "微笑",
                        }],
                    },
                })

            record = await runtime.face_emotion.analyze_now("annie-a", manual=False)
            self.assertIsNotNone(record)
            self.assertEqual(record["emotion"], "happy")
            self.assertTrue(record["has_image"])
            self.assertEqual(len(d3_client.calls), 1)
            self.assertTrue(d3_client.calls[0]["images"][0].startswith("data:image/jpeg;base64,"))
            self.assertEqual(len(brain_llm.calls), 1)
            self.assertEqual(record["action_script"], "wink_left")
            self.assertEqual(record["action_status"], "published_unknown")

            # Wait briefly for EventService._drain to submit external speech turn
            for _ in range(40):
                if submitted:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(len(submitted), 1)
            self.assertEqual(submitted[0]["source"], "external")
            self.assertTrue(submitted[0]["listen_after"])

            # Simulate Realtime finishing that turn with real spoken words
            client_a.publish("turn.done", turn_id="turn-emo-1",
                             text="哟，今天碰上啥好事啦，笑得这么开心？", status="completed")

            # Wait for DisplayOutbox worker to flush reb_display messages
            display_pub = next(p for p in publishers if p.channel == "display")
            for _ in range(50):
                events = [m["data"]["event"] for m in display_pub.messages]
                if "emotion.perceived" in events and events.count("emotion.output") >= 2:
                    break
                await asyncio.sleep(0.02)

            display_events = [m["data"] for m in display_pub.messages]
            perceived_msgs = [d for d in display_events if d["event"] == "emotion.perceived"]
            output_msgs = [d for d in display_events if d["event"] == "emotion.output"]
            self.assertTrue(perceived_msgs)
            self.assertTrue(output_msgs)
            # Big screen anonymizes visitor name while workbench snapshot keeps full context.
            self.assertNotIn("张三", perceived_msgs[-1]["perception_text"])
            self.assertEqual(output_msgs[-1]["stage"], "completed")
            self.assertEqual(output_msgs[-1]["speech_text"], "哟，今天碰上啥好事啦，笑得这么开心？")

            # Robot B remains completely isolated (no history leaked from A)
            snap_a = runtime.face_emotion_snapshot("annie-a")
            snap_b = runtime.face_emotion_snapshot("annie-b")
            self.assertEqual(len(snap_a["history"]), 1)
            self.assertEqual(len(snap_b["history"]), 0)
            self.assertEqual(snap_a["latest"]["speech_text"], "哟，今天碰上啥好事啦，笑得这么开心？")
            self.assertEqual(len(snap_a["display_messages"]), 2)
        finally:
            await runtime.close()

    async def test_graceful_fallback_when_d3_and_llm_fail(self):
        d3_route = FakeD3Route(FakeDecisionClient(fail=True), ready=True)
        brain_llm = FakeBrainLlm(fail=True)
        runtime = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "fe-fallback.db",
            d3_route=d3_route,
            face_emotion_options={"enabled": True},
            face_emotion_llm=brain_llm,
        )
        await runtime.start()
        try:
            record = await runtime.face_emotion.analyze_now(
                "annie-a", manual=True, expression="惊讶", force_output=True,
            )
            self.assertEqual(record["emotion"], "surprised")
            self.assertEqual(record["model"], "rule-fallback")
            self.assertTrue(record["perception_text"])
            self.assertTrue(record["thinking_text"])
            self.assertEqual(runtime.face_emotion.stats["annie-a"]["decision_failures"], 1)
            self.assertEqual(runtime.face_emotion.stats["annie-a"]["llm_failures"], 1)
        finally:
            await runtime.close()


class FaceEmotionHttpApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[1] / "var", prefix="fe-http-",
        )
        self.tmp = Path(self._tmp.name)
        (self.tmp / "index.html").write_text("<html>ok</html>", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_face_emotion_get_post_and_room_observations_summary(self):
        runtime = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "api.db",
            face_emotion_options={"enabled": True},
        )
        app = create_app(runtime, self.tmp)
        with TestClient(app) as client:
            obs = client.get("/api/robots/annie-a/room-observations")
            self.assertEqual(obs.status_code, 200)
            self.assertEqual(obs.json()["face_emotion"]["state"], "waiting")

            res = client.post(
                "/api/robots/annie-a/face-emotion/analyze",
                json={"expression": "微笑", "force_output": True},
            )
            self.assertEqual(res.status_code, 200)
            body = res.json()
            self.assertEqual(body["record"]["emotion"], "happy")
            self.assertEqual(body["record"]["source"], "manual_test")
            self.assertTrue(body["record"]["perception_text"])
            self.assertTrue(body["record"]["thinking_text"])
            self.assertEqual(len(body["snapshot"]["display_messages"]), 2)

            snap = client.get("/api/robots/annie-a/face-emotion")
            self.assertEqual(snap.status_code, 200)
            self.assertEqual(snap.json()["latest"]["emotion"], "happy")

            obs2 = client.get("/api/robots/annie-a/room-observations")
            self.assertEqual(obs2.json()["face_emotion"]["state"], "active")
            self.assertEqual(obs2.json()["face_emotion"]["emotion"], "happy")
