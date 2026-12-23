"""Facial emotion perception, brain output deliberation, display wire format, and Web API tests."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from annie_adapters import RoomServerConfig
from tests.test_phase5 import FakeSocket
from annie_brain.face_emotion import (
    BrainPlanStreamParser,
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


class FakeStreamingBrainLlm:
    def __init__(self, chunks, *, model="qwen3.8-flash", supports_images=False, fail=False):
        self.chunks = list(chunks)
        self.model = model
        self.supports_images = supports_images
        self.fail = fail
        self.calls = []

    async def stream_complete(self, system, user, *, max_tokens=240, images=None):
        self.calls.append({"system": system, "user": user, "max_tokens": max_tokens, "images": images})
        if self.fail:
            raise TimeoutError("vlm slow")
        for chunk in self.chunks:
            await asyncio.sleep(0)
            yield chunk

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
        self.assertIn("has_person", questions)
        self.assertIn("附图", questions["emotion"]["instructions"])
        self.assertIn("action_script", questions)
        parsed = parse_decision_answers({
            "has_person": {"choice": "yes", "confidence": 0.96},
            "emotion": {"choice": "happy", "confidence": 0.91,
                        "probabilities": {"happy": 0.91, "neutral": 0.06, "curious": 0.03}},
            "intensity": {"choice": "moderate", "confidence": 0.8},
            "output_mode": {"choice": "speech_and_action", "confidence": 0.85},
            "action_script": {"choice": "wink_left", "confidence": 0.77},
        }, allowed_actions=("wink_left",), catalog={"wink_left": {"name": "左眼 Wink"}})
        self.assertTrue(parsed["person_visible"])
        self.assertEqual(parsed["has_person_confidence"], 0.96)
        self.assertEqual(parsed["emotion"], "happy")
        self.assertEqual(parsed["confidence"], 0.91)
        self.assertEqual(parsed["top_emotions"][0]["id"], "happy")
        self.assertEqual(parsed["output_mode"], "speech_and_action")
        self.assertEqual(parsed["action_script"], "wink_left")
        self.assertEqual(parsed["action_name"], "左眼 Wink")

        # Empty frame or low person confidence must resolve to person_visible=False
        empty = parse_decision_answers({
            "has_person": {"choice": "no", "confidence": 0.93},
            "emotion": {"choice": "focused", "confidence": 0.35},
        })
        self.assertFalse(empty["person_visible"])
        low_person = parse_decision_answers({
            "has_person": {"choice": "yes", "confidence": 0.42},
            "emotion": {"choice": "neutral", "confidence": 0.4},
        }, person_min_confidence=0.6)
        self.assertFalse(low_person["person_visible"])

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

        # LLM occasionally wraps action_script / enum fields in lists or dicts: must not crash.
        weird = json.dumps({
            "emotion": "happy",
            "intensity": ["moderate"],
            "output_mode": ["action"],
            "action_script": ["invalid_one", "wink_left"],
            "expression": ["喜"],
            "perception_text": "看到你在笑。",
            "thinking_text": "对方心情挺好，做个小动作呼应一下。",
        }, ensure_ascii=False)
        weird_plan = parse_brain_plan(weird, allowed_actions=("wink_left", "agree_micro_nod"))
        self.assertIsNotNone(weird_plan)
        self.assertEqual(weird_plan["action_script"], "wink_left")
        self.assertEqual(weird_plan["intensity"], "moderate")
        self.assertEqual(weird_plan["output_mode"], "observe")
        self.assertEqual(weird_plan["expression"], "喜")

        empty_list = json.dumps({
            "emotion": "neutral",
            "action_script": [],
            "perception_text": "看到你在看屏幕。",
            "thinking_text": "静静陪着就好。",
        }, ensure_ascii=False)
        self.assertIsNone(parse_brain_plan(empty_list, allowed_actions=("wink_left",))["action_script"])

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

    def test_stream_parser_and_tagged_plan_parsing(self):
        parser = BrainPlanStreamParser()
        chunks = [
            "感", "知：看到张三嘴角", "微扬，挺放松的。\n",
            "思考：对方心情不错，", "轻轻点个头就好。\n",
            "输出：微微点头回应。\n",
            "语气：语气轻快带笑，", "顺着好心情聊。\n",
            '方案：{"emotion":"happy","emotion_label":"开心微笑","intensity":"moderate",'
            '"output_mode":"action","action_script":"wink_left","expression":"喜",'
            '"sound_cue":null,"speech_intent":null}',
        ]
        events = []
        for chunk in chunks:
            events.extend(parser.feed(chunk))
        events.extend(parser.finish())
        fields_seen = [evt[0] for evt in events]
        self.assertIn("perception", fields_seen)
        self.assertIn("thinking", fields_seen)
        self.assertIn("output", fields_seen)
        self.assertIn("tone", fields_seen)
        self.assertNotIn("plan", fields_seen)
        self.assertEqual(parser.fields["perception"], "看到张三嘴角微扬，挺放松的。")
        self.assertEqual(parser.fields["thinking"], "对方心情不错，轻轻点个头就好。")
        self.assertEqual(parser.fields["output"], "微微点头回应。")
        self.assertEqual(parser.fields["tone"], "语气轻快带笑，顺着好心情聊。")

        plan = parse_brain_plan(parser.raw, allowed_actions=("wink_left",))
        self.assertIsNotNone(plan)
        self.assertEqual(plan["emotion"], "happy")
        self.assertEqual(plan["action_script"], "wink_left")
        self.assertEqual(plan["perception_text"], "看到张三嘴角微扬，挺放松的。")
        self.assertEqual(plan["output_text"], "微微点头回应。")
        self.assertEqual(plan["reply_tone"], "语气轻快带笑，顺着好心情聊。")

        # Partial stream without 方案 line still salvages streamed text using decision_hint
        salvaged = parse_brain_plan(
            "感知：你眼神挺好奇的。\n思考：先保持安静观察一下。\n输出：静静陪伴。",
            decision_hint={"emotion": "curious", "intensity": "subtle", "output_mode": "observe"},
        )
        self.assertIsNotNone(salvaged)
        self.assertEqual(salvaged["emotion"], "curious")
        self.assertEqual(salvaged["perception_text"], "你眼神挺好奇的。")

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

        empty_msg = build_display_message("emotion.perceived", {
            "ts_ms": 1236, "cycle_id": "c0", "person_present": False, "people_count": 0,
            "emotion": "neutral", "emotion_label": "无人画面", "emoji": "👀",
            "intensity": "subtle", "intensity_label": "无",
            "display_perception_text": "当前画面里没有人。",
            "source": "livekit_camera", "has_image": True,
        }, "annie-a", "roomv2")
        self.assertFalse(empty_msg["data"]["person_present"])
        self.assertIsNone(empty_msg["data"]["emotion"])
        self.assertIsNone(empty_msg["data"]["intensity"])
        self.assertEqual(empty_msg["data"]["emotion_label"], "无人画面")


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

    def test_emotion_scene_ignores_distant_and_faceless_background_people(self):
        clock = FakeClock()
        monitor = RoomMonitor("roomv2", clock=clock)
        # Real office background payload: far distance, no_face, tiny normalized bboxes.
        for _ in range(2):
            clock.now += 1
            monitor.on_visual({
                "type": "visualllm",
                "description": "办公室远景有多人坐着",
                "observations": {
                    "version": 1, "people_count": 2, "looking_at": None,
                    "people": [
                        {
                            "subject_id": "far_1", "label": "一位朋友", "known": False,
                            "identity_state": "no_face", "is_gaze_target": False,
                            "position": {"side": "right", "distance": "far",
                                         "text": "在右边，离我比较远",
                                         "bbox_norm": [0.73, 0.19, 0.77, 0.34]},
                            "action": "坐着",
                        },
                        {
                            "subject_id": "far_2", "label": "另一位朋友", "known": False,
                            "identity_state": "no_face", "is_gaze_target": False,
                            "position": {"side": "center", "distance": "medium",
                                         "text": "在正前方",
                                         "bbox_norm": [0.57, 0.41, 0.62, 0.53]},
                            "action": "玩手机",
                        },
                    ],
                },
            })
        scene = monitor.emotion_scene()
        self.assertFalse(scene["person_present"])
        self.assertEqual(scene["people_count"], 0)
        self.assertEqual(scene["far_people_count"], 2)
        # General visual dialogue context still preserves observations unchanged.
        self.assertIn("一位朋友", monitor.current_visual(connected=True))

        # Mixed scene: 1 distant background figure + 1 clear foreground person -> keep only the foreground person!
        for _ in range(2):
            clock.now += 1
            monitor.on_visual({
                "type": "visualllm",
                "description": "近处有人微笑，远处有人坐着",
                "observations": {
                    "version": 1, "people_count": 2, "looking_at": "near_1",
                    "people": [
                        {
                            "subject_id": "far_1", "label": "一位朋友", "known": False,
                            "identity_state": "no_face", "is_gaze_target": False,
                            "position": {"side": "right", "distance": "far",
                                         "text": "在右边，离我比较远",
                                         "bbox_norm": [0.73, 0.19, 0.77, 0.34]},
                            "action": "坐着",
                        },
                        {
                            "subject_id": "near_1", "label": "另一位朋友", "known": False,
                            "identity_state": "unknown", "is_gaze_target": True,
                            "position": {"side": "center", "distance": "near",
                                         "text": "在我面前",
                                         "bbox_norm": [0.32, 0.12, 0.68, 0.88]},
                            "action": "看着我", "expression": "微笑",
                        },
                    ],
                },
            })
        mixed = monitor.emotion_scene()
        self.assertTrue(mixed["person_present"])
        self.assertEqual(mixed["people_count"], 1)
        self.assertEqual(mixed["position"], "在我面前")
        self.assertEqual(mixed["raw_expression"], "微笑")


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
            "has_person": {"choice": "yes", "confidence": 0.95},
            "emotion": {"choice": "happy", "confidence": 0.92,
                        "probabilities": {"happy": 0.92, "curious": 0.05, "neutral": 0.03}},
            "intensity": {"choice": "moderate", "confidence": 0.83},
            "output_mode": {"choice": "speech_and_action", "confidence": 0.88},
            "action_script": {"choice": "wink_left", "confidence": 0.8},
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
            self.assertTrue(record["frame_url"].endswith(f"/frame/{record['cycle_id']}"))
            self.assertEqual(runtime.face_emotion.frame_bytes("annie-a", record["cycle_id"]), frames.jpeg)
            self.assertEqual(record["face_info"]["subject"], "张三")
            self.assertTrue(record["face_info"]["subject_known"])
            self.assertEqual(record["face_info"]["position"], "在我面前")
            self.assertEqual(record["decision_detail"]["emotion"]["choice"], "happy")
            self.assertEqual(record["decision_detail"]["emotion"]["confidence"], 0.92)
            self.assertEqual(record["decision_detail"]["has_person"]["choice"], "yes")
            self.assertFalse(record["llm_detail"]["used_fallback"])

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

    async def test_no_person_and_camera_timeout_never_hallucinate_person(self):
        # Case 1: d3 says has_person=no on camera frame -> honest no_person, LLM never called, frame kept
        d3_empty = FakeDecisionClient({
            "has_person": {"choice": "no", "confidence": 0.94},
            "emotion": {"choice": "none", "confidence": 0.91},
        })
        d3_route = FakeD3Route(d3_empty, ready=True)
        brain_llm = FakeBrainLlm('{"emotion":"neutral","perception_text":"编造","thinking_text":"编造"}')
        frames = FakeFrames(jpeg=b"\xff\xd8\xff\xe0EMPTYROOM\xff\xd9")
        runtime = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "fe-empty.db",
            d3_route=d3_route,
            camera_frames={"annie-a": frames},
            face_emotion_options={"enabled": True},
            face_emotion_llm=brain_llm,
        )
        await runtime.start()
        try:
            rec = await runtime.face_emotion.analyze_now("annie-a", manual=True)
            self.assertFalse(rec["person_present"])
            self.assertEqual(rec["emotion_label"], "无人画面")
            self.assertTrue(rec["has_image"])
            self.assertEqual(runtime.face_emotion.frame_bytes("annie-a", rec["cycle_id"]), frames.jpeg)
            self.assertEqual(rec["decision_detail"]["has_person"]["choice"], "no")
            self.assertEqual(len(brain_llm.calls), 0)
        finally:
            await runtime.close()

        # Case 2: d3 times out on camera-only frame -> never calls text-only LLM, never marks d3 down
        class TimeoutDecision(FakeDecisionClient):
            async def ask(self, state, questions, *, timeout=None, images=None):
                raise TimeoutError("slow frame")

        d3_slow_route = FakeD3Route(TimeoutDecision(), ready=True)
        brain_llm2 = FakeBrainLlm('{"emotion":"neutral","perception_text":"编造","thinking_text":"编造"}')
        runtime2 = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "fe-timeout.db",
            d3_route=d3_slow_route,
            camera_frames={"annie-a": frames},
            face_emotion_options={"enabled": True},
            face_emotion_llm=brain_llm2,
        )
        await runtime2.start()
        try:
            rec2 = await runtime2.face_emotion.analyze_now("annie-a", manual=True)
            self.assertFalse(rec2["person_present"])
            self.assertEqual(rec2["decision_detail"]["error"], "TimeoutError")
            self.assertEqual(len(brain_llm2.calls), 0)
            self.assertTrue(d3_slow_route.ready)  # transient timeout must not mark d3 down
        finally:
            await runtime2.close()

        # Case 3: observations_v1 + real JPEG when d3 raises ReadTimeout MUST NOT fall through to
        # blind text-only Stage-2 LLM (which previously hallucinated curious + micro_tilt on timeout).
        d3_obs_timeout = FakeD3Route(TimeoutDecision(), ready=True)
        blind_llm = FakeBrainLlm('{"emotion":"curious","perception_text":"编造","thinking_text":"编造"}')
        rt_obs_timeout = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2", actions=("micro_tilt",))],
            self.tmp / "fe-obs-timeout.db",
            d3_route=d3_obs_timeout,
            camera_frames={"annie-a": frames},
            action_catalog=Path(__file__).resolve().parents[1] / "config/action_scripts.json",
            actions_enabled=False,
            face_emotion_options={"enabled": True},
            face_emotion_llm=blind_llm,
        )
        await rt_obs_timeout.start()
        try:
            for _ in range(2):
                rt_obs_timeout.room_monitors["annie-a"].on_visual({
                    "type": "visualllm",
                    "description": "面前有人",
                    "observations": {
                        "version": 1, "people_count": 1, "looking_at": "p1",
                        "people": [{
                            "subject_id": "p1", "label": "一位朋友", "known": False,
                            "identity_state": "unknown", "is_gaze_target": True,
                            "position": {"side": "center", "distance": "near", "text": "在我面前"},
                            "action": "玩手机",
                        }],
                    },
                })
            rec_to = await rt_obs_timeout.face_emotion.analyze_now("annie-a", manual=False)
            self.assertIsNone(rec_to)
            self.assertFalse(rt_obs_timeout.face_emotion.latest["annie-a"]["person_present"])
            self.assertEqual(len(blind_llm.calls), 0)
            self.assertTrue(d3_obs_timeout.ready)
        finally:
            await rt_obs_timeout.close()

        # Case 4: distant-only observations_v1 short-circuits before calling d3 or LLM at all!
        d3_never = FakeDecisionClient({
            "has_person": {"choice": "yes", "confidence": 0.99},
            "emotion": {"choice": "curious", "confidence": 0.99},
        })
        rt_far = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "fe-far.db",
            d3_route=FakeD3Route(d3_never, ready=True),
            camera_frames={"annie-a": frames},
            face_emotion_options={"enabled": True},
            face_emotion_llm=blind_llm,
        )
        await rt_far.start()
        try:
            for _ in range(2):
                rt_far.room_monitors["annie-a"].on_visual({
                    "type": "visualllm",
                    "description": "远处工位坐着6个人",
                    "observations": {
                        "version": 1, "people_count": 1, "looking_at": None,
                        "people": [{
                            "subject_id": "p_far", "label": "一位朋友", "known": False,
                            "identity_state": "no_face", "is_gaze_target": False,
                            "position": {"side": "center", "distance": "far",
                                         "text": "在正前方，离我比较远",
                                         "bbox_norm": [0.57, 0.41, 0.62, 0.53]},
                            "action": "穿黑色长袖上衣，似乎在休息或玩手机",
                        }],
                    },
                })
            rec_far = await rt_far.face_emotion.analyze_now("annie-a", manual=True)
            self.assertFalse(rec_far["person_present"])
            self.assertIn("远处看不清", rec_far["perception_text"])
            self.assertEqual(len(d3_never.calls), 0)
            self.assertEqual(len(blind_llm.calls), 0)
        finally:
            await rt_far.close()

    async def test_streaming_llm_emits_init_deltas_and_anonymized_display_events(self):
        d3_client = FakeDecisionClient({
            "has_person": {"choice": "yes", "confidence": 0.95},
            "emotion": {"choice": "happy", "confidence": 0.9, "probabilities": {"happy": 0.9, "neutral": 0.1}},
            "intensity": {"choice": "moderate", "confidence": 0.85},
            "output_mode": {"choice": "action", "confidence": 0.8},
            "action_script": {"choice": "wink_left", "confidence": 0.78},
        })
        d3_route = FakeD3Route(d3_client, ready=True)
        stream_llm = FakeStreamingBrainLlm([
            "感知：看到张三", "笑得很开心。\n",
            "思考：张三状态很好，", "我眨下眼回应。\n",
            "输出：俏皮眨左眼。\n",
            "语气：语气轻快带笑，", "自然接话。\n",
            '方案：{"emotion":"happy","emotion_label":"开心微笑","intensity":"moderate",'
            '"output_mode":"action","action_script":"wink_left","expression":"喜",'
            '"sound_cue":null,"speech_intent":null}',
        ])
        shared_frames = FakeFrames(jpeg=b"\xff\xd8\xff\xe0STREAM\xff\xd9")
        display_pubs = {}

        def pub_factory(*args, **kwargs):
            pub = RecordingPublisher(*args, **kwargs)
            if kwargs.get("channel") == "display":
                display_pubs[args[1]] = pub
            return pub

        runtime = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2", actions=("wink_left",))],
            self.tmp / "stream.db",
            _room_config(),
            realtime_key="test-key",
            realtime_socket_factory=FakeSocket,
            tts_voice="fake-voice",
            room_tts_factory=pub_factory,
            d3_route=d3_route,
            camera_frames={"annie-a": shared_frames},
            action_catalog=Path(__file__).resolve().parents[1] / "config/action_scripts.json",
            actions_enabled=False,
            face_emotion_options={"enabled": True, "camera_routing_mode": "auto_active"},
            face_emotion_llm=stream_llm,
        )
        await runtime.start()
        try:
            for _ in range(2):
                runtime.room_monitors["annie-a"].on_visual({
                    "type": "visualllm",
                    "description": "张三正笑着看过来",
                    "observations": {
                        "version": 1, "people_count": 1, "looking_at": "p1",
                        "people": [{
                            "subject_id": "p1", "label": "张三", "name": "张三", "known": True,
                            "identity_confidence": 0.9, "is_gaze_target": True,
                            "position": {"text": "在我面前"}, "action": "看着我", "expression": "微笑",
                        }],
                    },
                })
            rec = await runtime.face_emotion.analyze_now("annie-a", manual=True, force_output=True)
            await asyncio.sleep(0.05)

            self.assertTrue(rec["llm_detail"]["streamed"])
            self.assertIsNotNone(rec["llm_detail"]["ttft_ms"])
            self.assertEqual(rec["reply_tone"], "语气轻快带笑，自然接话。")
            # Real-time injection into Realtime conversation instructions
            client_a = runtime.realtime["annie-a"]
            for _ in range(30):
                if client_a.ready:
                    break
                await asyncio.sleep(0.01)
            hint = runtime.face_emotion.dialogue_hint("annie-a")
            self.assertIn("眼前访客实时情绪与说话语气", hint)
            self.assertIn("语气轻快带笑，自然接话。", hint)
            if client_a._visual_base_instructions is not None:
                combined = client_a._combined_instructions(None)
                self.assertIn("语气轻快带笑，自然接话。", combined)

            events = runtime.realtime["annie-a"].since(0)["events"]
            deltas = [e for e in events if e["kind"] == "emotion.delta"]
            self.assertTrue(any(e["field"] == "init" and e.get("frame_url") for e in deltas))
            self.assertTrue(any(e["field"] == "perception" for e in deltas))
            self.assertTrue(any(e["field"] == "thinking" for e in deltas))
            self.assertTrue(any(e["field"] == "output" for e in deltas))
            self.assertTrue(any(e["field"] == "tone" for e in deltas))

            display_msgs = display_pubs["roomv2"].messages
            display_deltas = [m for m in display_msgs if m["data"]["event"] == "emotion.delta"]
            self.assertTrue(display_deltas)
            output_msgs = [m for m in display_msgs if m["data"]["event"] == "emotion.output"]
            self.assertTrue(output_msgs)
            self.assertEqual(output_msgs[-1]["data"]["reply_tone"], "语气轻快带笑，自然接话。")
            for msg in display_msgs:
                self.assertNotIn("张三", json.dumps(msg, ensure_ascii=False))

            # When person leaves, dialogue hint must clear immediately
            runtime.face_emotion._note_no_person("annie-a", "observations_v1")
            self.assertEqual(runtime.face_emotion.dialogue_hint("annie-a"), "")
        finally:
            await runtime.close()

    async def test_shared_livekit_camera_routing_auto_active_follows_green_dot_and_one_to_one(self):
        shared_frames = FakeFrames(jpeg=b"\xff\xd8\xff\xe0SHARED\xff\xd9", room_name="robot-test")
        d3_client = FakeDecisionClient({
            "has_person": {"choice": "yes", "confidence": 0.92},
            "emotion": {"choice": "curious", "confidence": 0.8},
            "intensity": {"choice": "moderate", "confidence": 0.75},
            "output_mode": {"choice": "observe", "confidence": 0.8},
        })
        d3_route = FakeD3Route(d3_client, ready=True)
        robots = [
            RobotConfig("annie-a", room_id="roomv2"),
            RobotConfig("annie-b", room_id="roomv3", livekit_room_of="annie-a"),
            RobotConfig("annie-small", room_id="roomv4", livekit_room_of="annie-a"),
        ]
        runtime = HarborRuntime(
            robots,
            self.tmp / "routing.db",
            d3_route=d3_route,
            camera_frames={"annie-a": shared_frames, "annie-b": shared_frames, "annie-small": shared_frames},
            face_emotion_options={"enabled": True, "camera_routing_mode": "auto_active", "min_interval_seconds": 0.01},
        )
        await runtime.start()
        try:
            fe = runtime.face_emotion
            # No green dot yet -> falls back to stream owner annie-a
            self.assertEqual(fe.routing_state("annie-a")["active_robot_id"], "annie-a")
            self.assertTrue(fe.routing_state("annie-a")["is_active"])
            self.assertFalse(fe.routing_state("annie-b")["is_active"])
            self.assertFalse(fe.routing_state("annie-small")["is_active"])
            self.assertEqual(fe.summary("annie-b")["state"], "standby")

            # Green dot comes online on annie-b -> switches active ownership exclusively to annie-b!
            runtime.audio_devices["annie-b"].report({
                "type": "robot.head.active",
                "data": {"sender": "room_audio", "instance_id": "head-b", "head_name": "B头"},
            })
            self.assertEqual(fe.routing_state("annie-a")["active_robot_id"], "annie-b")
            self.assertTrue(fe.routing_state("annie-b")["is_active"])
            self.assertFalse(fe.routing_state("annie-a")["is_active"])
            self.assertFalse(fe.routing_state("annie-small")["is_active"])

            # Clear calls and trigger periodic schedule across all 3 robots: ONLY annie-b may call d3!
            await asyncio.sleep(0.05)
            d3_client.calls.clear()
            for rid in ("annie-a", "annie-b", "annie-small"):
                fe.last_scan_at[rid] = -1e9
                fe._maybe_schedule(rid, periodic=True)
            await asyncio.sleep(0.08)
            self.assertEqual(len(d3_client.calls), 1)
            self.assertIsNotNone(fe.latest["annie-b"])
            self.assertIsNone(fe.latest["annie-a"])
            self.assertIsNone(fe.latest["annie-small"])

            # Manual analyze on standby annie-a still works on explicit click
            manual_rec = await fe.analyze_now("annie-a", manual=True)
            self.assertIsNotNone(manual_rec)
            self.assertTrue(manual_rec["person_present"])
        finally:
            await runtime.close()

        # In one_to_one mode, all 3 robots are active independently (3 separate requests)
        d3_client2 = FakeDecisionClient({
            "has_person": {"choice": "yes", "confidence": 0.92},
            "emotion": {"choice": "happy", "confidence": 0.85},
            "intensity": {"choice": "moderate", "confidence": 0.75},
            "output_mode": {"choice": "observe", "confidence": 0.8},
        })
        runtime_1to1 = HarborRuntime(
            robots,
            self.tmp / "routing_1to1.db",
            d3_route=FakeD3Route(d3_client2, ready=True),
            camera_frames={"annie-a": shared_frames, "annie-b": shared_frames, "annie-small": shared_frames},
            face_emotion_options={"enabled": True, "camera_routing_mode": "one_to_one", "min_interval_seconds": 0.01},
        )
        await runtime_1to1.start()
        try:
            fe2 = runtime_1to1.face_emotion
            for rid in ("annie-a", "annie-b", "annie-small"):
                self.assertTrue(fe2.routing_state(rid)["is_active"])
                fe2.last_scan_at[rid] = -1e9
                fe2._maybe_schedule(rid, periodic=True)
            await asyncio.sleep(0.1)
            self.assertEqual(len(d3_client2.calls), 3)
        finally:
            await runtime_1to1.close()

    async def test_repeated_no_person_scans_never_evict_historical_emotion_frames(self):
        curious_jpeg = b"\xff\xd8\xff\xe0CURIOUS_FRAME\xff\xd9"
        frames = FakeFrames(jpeg=curious_jpeg, room_name="robot-test")
        d3_client = FakeDecisionClient({
            "has_person": {"choice": "yes", "confidence": 0.91},
            "emotion": {"choice": "curious", "confidence": 0.8},
            "intensity": {"choice": "moderate", "confidence": 0.75},
            "output_mode": {"choice": "observe", "confidence": 0.8},
        })
        runtime = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "frame_retention.db",
            d3_route=FakeD3Route(d3_client, ready=True),
            camera_frames={"annie-a": frames},
            face_emotion_options={"enabled": True},
        )
        await runtime.start()
        try:
            fe = runtime.face_emotion
            curious_rec = await fe.analyze_now("annie-a", manual=False)
            self.assertIsNotNone(curious_rec)
            curious_id = curious_rec["cycle_id"]
            self.assertEqual(fe.frame_bytes("annie-a", curious_id), curious_jpeg)

            # Simulate 50 consecutive empty-room background scans (> HISTORY_LIMIT=30)
            d3_client.answers = {
                "has_person": {"choice": "no", "confidence": 0.94},
                "emotion": {"choice": "none", "confidence": 0.94},
            }
            last_empty_jpeg = None
            for idx in range(50):
                last_empty_jpeg = f"\xff\xd8\xff\xe0EMPTY_{idx}\xff\xd9".encode("latin1")
                frames.jpeg = last_empty_jpeg
                await fe.analyze_now("annie-a", manual=False)

            # Historical curious frame must STILL be cached (zero 404 eviction!)
            self.assertEqual(fe.frame_bytes("annie-a", curious_id), curious_jpeg)
            latest_empty = fe.latest["annie-a"]
            self.assertFalse(latest_empty["person_present"])
            self.assertEqual(fe.frame_bytes("annie-a", latest_empty["cycle_id"]), last_empty_jpeg)
            # Frame store stays strictly bounded to live history rows (no orphan keys)
            self.assertEqual(len(fe._frames["annie-a"]), len(fe.history["annie-a"]))
        finally:
            await runtime.close()

    async def test_d3_offline_vlm_fallback_reads_camera_jpeg_no_person_and_person_stream(self):
        from annie_adapters.diary_summary import DiarySummarizer

        # 1. Verify DiarySummarizer attaches image_url and sets enable_thinking=False for qwen3.8-flash
        captured = {}

        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": '{"ok":true}'}}]}

        class FakeHttpClient:
            async def post(self, url, *, json, headers):
                captured["body"] = json
                return FakeResponse()

        summarizer = DiarySummarizer("k", model="qwen3.8-flash", client=FakeHttpClient())
        await summarizer.complete("sys", "usr", images=["data:image/jpeg;base64,AAAA"])
        self.assertIs(captured["body"]["enable_thinking"], False)
        user_content = captured["body"]["messages"][1]["content"]
        self.assertEqual(user_content[0]["type"], "image_url")
        self.assertEqual(user_content[0]["image_url"]["url"], "data:image/jpeg;base64,AAAA")

        # 2. d3 offline + empty room -> VLM fallback streams "无人：..." and returns honest no_person
        frames = FakeFrames(jpeg=b"\xff\xd8\xff\xe0VLM_EMPTY\xff\xd9", room_name="robot-test")
        vlm_empty = FakeStreamingBrainLlm(
            ["无人：画面里只有空工位和背景，没有人。\n"],
            model="qwen3.8-flash",
            supports_images=True,
        )
        runtime_empty = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "vlm_empty.db",
            d3_route=FakeD3Route(FakeDecisionClient(fail=True), ready=False),
            camera_frames={"annie-a": frames},
            face_emotion_options={"enabled": True, "vlm_fallback_enabled": True},
            face_emotion_llm=vlm_empty,
        )
        await runtime_empty.start()
        try:
            snap_init = runtime_empty.face_emotion_snapshot("annie-a")
            self.assertEqual(snap_init["models"]["vlm_fallback_model"], "qwen3.8-flash")
            rec = await runtime_empty.face_emotion.analyze_now("annie-a", manual=True)
            self.assertFalse(rec["person_present"])
            self.assertEqual(rec["emotion_label"], "无人画面")
            self.assertEqual(rec["decision_detail"]["judge"], "vlm_fallback")
            self.assertEqual(rec["decision_detail"]["has_person"]["choice"], "no")
            self.assertEqual(len(vlm_empty.calls), 1)
            self.assertTrue(vlm_empty.calls[0]["images"][0].startswith("data:image/jpeg;base64,"))
            self.assertEqual(runtime_empty.face_emotion.frame_bytes("annie-a", rec["cycle_id"]), frames.jpeg)
        finally:
            await runtime_empty.close()

        # 3. d3 offline + person visible -> VLM fallback streams perception/thinking/output/tone & injects dialogue hint
        vlm_person = FakeStreamingBrainLlm(
            [
                "感知：看到你对着镜头微微扬起嘴角，", "整个人很放松。\n",
                "思考：你心情挺好的，我轻轻点个头回应你。\n",
                "输出：选择【动作表情】：轻点小头。\n",
                "语气：语气轻快带笑，顺着好心情聊。\n",
                '方案：{"has_person":true,"people_count":1,"position":"画面中央",'
                '"face_action":"正对着镜头微笑","raw_expression":"微笑","emotion":"happy",'
                '"emotion_label":"开心微笑","confidence":0.82,"intensity":"moderate",'
                '"output_mode":"action","action_script":"wink_left","expression":"喜",'
                '"sound_cue":null,"speech_intent":null}',
            ],
            model="qwen3.8-flash",
            supports_images=True,
        )
        frames_p = FakeFrames(jpeg=b"\xff\xd8\xff\xe0VLM_PERSON\xff\xd9", room_name="robot-test")
        runtime_person = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2", actions=("wink_left",))],
            self.tmp / "vlm_person.db",
            d3_route=FakeD3Route(FakeDecisionClient(fail=True), ready=False),
            camera_frames={"annie-a": frames_p},
            action_catalog=Path(__file__).resolve().parents[1] / "config/action_scripts.json",
            actions_enabled=False,
            face_emotion_options={"enabled": True, "vlm_fallback_enabled": True, "min_interval_seconds": 0.01},
            face_emotion_llm=vlm_person,
        )
        await runtime_person.start()
        try:
            # Periodic scheduler must still run when d3 is offline because VLM fallback is ready!
            runtime_person.face_emotion.last_scan_at["annie-a"] = -1e9
            runtime_person.face_emotion._maybe_schedule("annie-a", periodic=True)
            await asyncio.sleep(0.08)
            rec_p = runtime_person.face_emotion.latest["annie-a"]
            self.assertIsNotNone(rec_p)
            self.assertTrue(rec_p["person_present"])
            self.assertEqual(rec_p["emotion"], "happy")
            self.assertEqual(rec_p["decision_detail"]["judge"], "vlm_fallback")
            self.assertTrue(rec_p["decision_detail"]["used_image"])
            self.assertEqual(rec_p["face_info"]["position"], "画面中央")
            self.assertEqual(rec_p["face_info"]["raw_expression"], "微笑")
            self.assertEqual(rec_p["reply_tone"], "语气轻快带笑，顺着好心情聊。")
            self.assertIn("语气轻快带笑", runtime_person.face_emotion.dialogue_hint("annie-a"))
            self.assertEqual(runtime_person.face_emotion.frame_bytes("annie-a", rec_p["cycle_id"]), frames_p.jpeg)
        finally:
            await runtime_person.close()

        # 4. VLM fallback failure/timeout -> honest no_person, never hallucinate
        vlm_fail = FakeStreamingBrainLlm([], model="qwen3.8-flash", supports_images=True, fail=True)
        runtime_fail = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "vlm_fail.db",
            d3_route=FakeD3Route(FakeDecisionClient(fail=True), ready=False),
            camera_frames={"annie-a": frames_p},
            face_emotion_options={"enabled": True, "vlm_fallback_enabled": True},
            face_emotion_llm=vlm_fail,
        )
        await runtime_fail.start()
        try:
            rec_f = await runtime_fail.face_emotion.analyze_now("annie-a", manual=True)
            self.assertFalse(rec_f["person_present"])
            self.assertEqual(rec_f["decision_detail"]["error"], "TimeoutError")
        finally:
            await runtime_fail.close()

        # 5. observations_v1 false positive (e.g. empty chair/coat/mannequin) while d3 is offline
        #    MUST still verify the actual LiveKit JPEG via qwen3.8-flash instead of trusting text-only
        #    decision-model-preview!
        text_decision_called = FakeDecisionClient({
            "has_person": {"choice": "yes", "confidence": 0.9},
            "emotion": {"choice": "neutral", "confidence": 0.74},
            "intensity": {"choice": "moderate", "confidence": 0.7},
            "output_mode": {"choice": "observe", "confidence": 0.7},
        })
        vlm_reject_chair = FakeStreamingBrainLlm(
            ["无人：画面里只有空工位、办公椅和机器人头模，没有真人。\n"],
            model="qwen3.8-flash",
            supports_images=True,
        )
        runtime_obs_fp = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "vlm_obs_fp.db",
            d3_route=FakeD3Route(FakeDecisionClient(fail=True), ready=False),
            decision_client=text_decision_called,
            camera_frames={"annie-a": frames},
            face_emotion_options={"enabled": True, "vlm_fallback_enabled": True},
            face_emotion_llm=vlm_reject_chair,
        )
        await runtime_obs_fp.start()
        try:
            for _ in range(2):
                runtime_obs_fp.room_monitors["annie-a"].on_visual({
                    "type": "visualllm",
                    "description": "穿黑色外套坐在桌前",
                    "observations": {
                        "version": 1, "people_count": 1,
                        "people": [{
                            "subject_id": "p1", "label": "一位朋友", "known": False,
                            "identity_state": "unknown",
                            "is_gaze_target": False, "position": {"side": "left", "distance": "near", "text": "在左边，离我比较近"},
                            "action": "穿黑色外套坐在桌前",
                        }],
                    },
                })
            self.assertTrue(runtime_obs_fp.room_monitors["annie-a"].emotion_scene()["person_present"])
            rec_fp = await runtime_obs_fp.face_emotion.analyze_now("annie-a", manual=True)
            self.assertFalse(rec_fp["person_present"])
            self.assertEqual(rec_fp["emotion_label"], "无人画面")
            self.assertEqual(rec_fp["decision_detail"]["judge"], "vlm_fallback")
            self.assertEqual(len(vlm_reject_chair.calls), 1)
            self.assertEqual(len(text_decision_called.calls), 0)  # skipped text-only decision!
        finally:
            await runtime_obs_fp.close()

        # 6. Text-only Stage-2 LLM cannot escalate a confident neutral Stage-1 verdict into speech
        calm_gated = apply_output_policy(
            {
                "emotion": "curious", "emotion_label": "好奇", "intensity": "moderate",
                "perception_text": "发呆中", "thinking_text": "逗逗他", "output_text": "开口搭话",
                "output_mode": "speech_and_action", "action_script": "wink_left",
                "expression": "喜", "sound_cue": None, "speech_intent": "嘿发什么呆呢",
            },
            allowed_actions=("wink_left",),
            catalog={"wink_left": {"name": "左眼 Wink"}},
            actions_enabled=True,
            can_voice=True,
            busy_talking=False,
            sleep_quiet=False,
            voice_cooldown=False,
            action_cooldown=False,
            confidence=0.74,
            min_confidence=0.45,
            decision_emotion="neutral",
            force_output=False,
        )
        self.assertEqual(calm_gated["emotion"], "neutral")
        self.assertEqual(calm_gated["gate_reason"], "calm_state")
        self.assertNotIn("speech", calm_gated["channels"])

    async def test_display_perceived_updates_after_vlm_fallback_and_stage2_refinement(self):
        # 1. VLM fallback streaming must not emit a stale emotion=neutral emotion.perceived;
        #    final emotion.perceived must carry the real resolved emotion ("happy").
        vlm_person = FakeStreamingBrainLlm(
            [
                "感知：看到面前朋友正开心笑着。\n",
                "思考：顺着这份好心情微笑回应。\n",
                "输出：选择【静静陪伴】：温和微笑陪伴。\n",
                "语气：轻松愉快。\n",
                '方案：{"has_person":true,"people_count":1,"position":"正前方",'
                '"face_action":"微笑","raw_expression":"开心","emotion":"happy",'
                '"emotion_label":"开心微笑","confidence":0.85,"intensity":"moderate",'
                '"output_mode":"observe","action_script":null,"expression":"喜",'
                '"sound_cue":null,"speech_intent":null}',
            ],
            model="qwen3.8-flash",
            supports_images=True,
        )
        frames = FakeFrames(jpeg=b"\xff\xd8\xff\xe0HAPPY\xff\xd9", room_name="robot-test")
        vlm_display = []

        class CaptureBox:
            def observe(self, kind, event):
                msg = build_display_message(kind, event, "annie-a", "roomv2")
                if msg is not None:
                    vlm_display.append(msg["data"])

            async def close(self):
                pass

        rt1 = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "vlm_disp.db",
            d3_route=FakeD3Route(FakeDecisionClient(fail=True), ready=False),
            camera_frames={"annie-a": frames},
            face_emotion_options={"enabled": True, "vlm_fallback_enabled": True},
            face_emotion_llm=vlm_person,
        )
        rt1.display_outboxes["annie-a"] = CaptureBox()
        await rt1.start()
        try:
            await rt1.face_emotion.analyze_now("annie-a", manual=True)
            perceived_msgs = [m for m in vlm_display if m["event"] == "emotion.perceived"]
            delta_msgs = [m for m in vlm_display if m["event"] == "emotion.delta"]
            self.assertEqual(len(perceived_msgs), 1)
            self.assertEqual(perceived_msgs[0]["emotion"], "happy")
            self.assertEqual(perceived_msgs[0]["emotion_label"], "开心微笑")
            # Streaming deltas before plan resolution never falsely broadcast "neutral"
            self.assertTrue(delta_msgs)
            self.assertTrue(all(m["emotion"] != "neutral" for m in delta_msgs))
        finally:
            await rt1.close()

        # 2. Normal d3 path: low-confidence Stage-1 neutral refined to Stage-2 curious MUST re-emit
        #    emotion.perceived with the updated final emotion so reb_display does not stay stuck on neutral.
        low_conf_d3 = FakeD3Route(FakeDecisionClient({
            "has_person": {"choice": "yes", "confidence": 0.9},
            "emotion": {"choice": "neutral", "confidence": 0.17},
            "intensity": {"choice": "moderate", "confidence": 0.5},
            "output_mode": {"choice": "observe", "confidence": 0.6},
        }), ready=True)
        refine_llm = FakeStreamingBrainLlm(
            [
                "感知：面前朋友正探头看着这边，透着好奇。\n",
                "思考：保持专注，随时准备回应。\n",
                "输出：选择【静静陪伴】：安静注视。\n",
                "语气：自然亲切。\n",
                '方案：{"emotion":"curious","emotion_label":"好奇期待","intensity":"moderate",'
                '"output_mode":"observe","action_script":null,"expression":"奇",'
                '"sound_cue":null,"speech_intent":null}',
            ],
            model="qwen3.8-flash",
            supports_images=True,
        )
        d3_display = []

        class CaptureBox2:
            def observe(self, kind, event):
                msg = build_display_message(kind, event, "annie-a", "roomv2")
                if msg is not None:
                    d3_display.append(msg["data"])

            async def close(self):
                pass

        rt2 = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "d3_refine_disp.db",
            d3_route=low_conf_d3,
            camera_frames={"annie-a": frames},
            face_emotion_options={"enabled": True},
            face_emotion_llm=refine_llm,
        )
        rt2.display_outboxes["annie-a"] = CaptureBox2()
        await rt2.start()
        try:
            await rt2.face_emotion.analyze_now("annie-a", manual=True)
            perceived_msgs = [m for m in d3_display if m["event"] == "emotion.perceived"]
            self.assertGreaterEqual(len(perceived_msgs), 2)
            self.assertEqual(perceived_msgs[-1]["emotion"], "curious")
            self.assertEqual(perceived_msgs[-1]["emotion_label"], "好奇期待")
        finally:
            await rt2.close()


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
        frames = FakeFrames(jpeg=b"\xff\xd8\xff\xe0FRAME\xff\xd9")
        d3_route = FakeD3Route(FakeDecisionClient({
            "has_person": {"choice": "yes", "confidence": 0.91},
            "emotion": {"choice": "happy", "confidence": 0.87},
            "intensity": {"choice": "moderate", "confidence": 0.8},
            "output_mode": {"choice": "observe", "confidence": 0.7},
        }), ready=True)
        runtime = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "api.db",
            d3_route=d3_route,
            camera_frames={"annie-a": frames},
            face_emotion_options={"enabled": True},
        )
        app = create_app(runtime, self.tmp)
        with TestClient(app) as client:
            obs = client.get("/api/robots/annie-a/room-observations")
            self.assertEqual(obs.status_code, 200)
            self.assertEqual(obs.json()["face_emotion"]["state"], "waiting")

            # Live frame endpoint returns actual JPEG even before first cycle
            live_img = client.get("/api/robots/annie-a/face-emotion/frame/latest")
            self.assertEqual(live_img.status_code, 200)
            self.assertEqual(live_img.headers["content-type"], "image/jpeg")
            self.assertEqual(live_img.content, frames.jpeg)

            # Live analyze captures cycle frame + decision detail
            live_res = client.post("/api/robots/annie-a/face-emotion/analyze", json={})
            self.assertEqual(live_res.status_code, 200)
            live_rec = live_res.json()["record"]
            self.assertTrue(live_rec["person_present"])
            self.assertTrue(live_rec["frame_url"])
            cycle_img = client.get(live_rec["frame_url"])
            self.assertEqual(cycle_img.status_code, 200)
            self.assertEqual(cycle_img.content, frames.jpeg)
            self.assertEqual(client.get("/api/robots/annie-a/face-emotion/frame/missing").status_code, 404)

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

    def test_longer_perception_text_and_configurable_scan_interval(self):
        from annie_runtime.__main__ import face_emotion_options

        long_desc = (
            "面前这位朋友正微微前倾着身子，眉眼舒展、嘴角自然地往上扬起，眼神亮晶晶地看着我，"
            "整个人透着一股轻松又带点期待的好心情，像是刚碰到什么顺心的小事，气氛特别放松自在。"
            "肩颈也没绷着，看着特别愿意聊两句的样子。"
        )
        self.assertGreater(len(long_desc), 100)
        plan = parse_brain_plan(
            f"感知：{long_desc}\n思考：对方心情不错，保持自然亲切回应。\n"
            "输出：选择【静静陪伴】：温和微笑陪伴。\n语气：轻松自然。\n"
            '方案：{"emotion":"happy","emotion_label":"开心微笑","intensity":"moderate","output_mode":"observe"}',
        )
        self.assertIsNotNone(plan)
        self.assertEqual(plan["perception_text"], long_desc)
        msg = build_display_message("emotion.perceived", {
            "ts_ms": 1, "cycle_id": "c_long", "person_present": True, "people_count": 1,
            "emotion": "happy", "emotion_label": "开心微笑", "emoji": "😊",
            "display_perception_text": long_desc,
        }, "annie-a", "roomv2")
        self.assertEqual(msg["data"]["perception_text"], long_desc)

        # Config and .env interval overrides work below and above 5s.
        opts_toml = face_emotion_options(
            {"emotion": {"enabled": True, "min_interval_seconds": 3.0, "change_interval_seconds": 1.5}},
            {"base_url": "https://example.invalid"},
            {},
        )["face_emotion_options"]
        self.assertEqual(opts_toml["min_interval_seconds"], 3.0)
        self.assertEqual(opts_toml["change_interval_seconds"], 1.5)

        opts_env = face_emotion_options(
            {"emotion": {"enabled": True, "min_interval_seconds": 5.0}},
            {"base_url": "https://example.invalid"},
            {"ANNIE_FACE_EMOTION_INTERVAL_SECONDS": "2.0",
             "ANNIE_FACE_EMOTION_CHANGE_INTERVAL_SECONDS": "1.2"},
        )["face_emotion_options"]
        self.assertEqual(opts_env["min_interval_seconds"], 2.0)
        self.assertEqual(opts_env["change_interval_seconds"], 1.2)

        # Periodic scheduling honors min_interval_seconds=2.0 (no longer clamped to 5.0s!).
        clock = FakeClock()
        d3_client = FakeDecisionClient({
            "has_person": {"choice": "no", "confidence": 0.9},
            "emotion": {"choice": "none", "confidence": 0.9},
        })
        rt = HarborRuntime(
            [RobotConfig("annie-a", room_id="roomv2")],
            self.tmp / "interval.db",
            d3_route=FakeD3Route(d3_client, ready=True),
            camera_frames={"annie-a": FakeFrames()},
            face_emotion_options={"enabled": True, "min_interval_seconds": 2.0},
        )
        rt.face_emotion.clock = clock
        rt.face_emotion.last_scan_at["annie-a"] = clock.now
        spawned = []
        rt.face_emotion._spawn = lambda coro: (spawned.append(True), coro.close())
        clock.now += 1.5
        rt.face_emotion._maybe_schedule("annie-a", periodic=True)
        self.assertEqual(len(spawned), 0)
        clock.now += 0.6  # elapsed = 2.1s >= 2.0s
        rt.face_emotion._maybe_schedule("annie-a", periodic=True)
        self.assertEqual(len(spawned), 1)
