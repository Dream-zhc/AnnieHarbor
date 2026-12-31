"""Turn-frozen speech style and raw duplex TTS parameter contracts."""

import asyncio
from dataclasses import FrozenInstanceError
from functools import wraps

import pytest
from annie_adapters.tts import MAX_VOLUME, NEUTRAL_INSTRUCTION, command
from annie_core.speech_style import (
    CHINESE_DIALECTS,
    PersonaTone,
    SpeechStyle,
    apply_persona_tone,
    choose_speech_style,
)
from annie_runtime.speech import SpeechOutput

from tests.test_phase4b import FakePublisher, FakeRobot, FakeTts


def async_test(function):
    @wraps(function)
    def run():
        return asyncio.run(function())
    return run


def test_style_defaults_are_immutable_and_neutral():
    style = SpeechStyle()
    assert (style.language, style.dialect, style.emotion) == ("zh", "unknown", "neutral")
    assert (style.rate, style.pitch, style.volume, style.source) == (1., 1., 50, "runtime_default")
    with pytest.raises(FrozenInstanceError):
        style.rate = 1.1


@pytest.mark.parametrize("kwargs", [
    {"language": "arbitrary"}, {"language": True}, {"dialect": []},
    {"emotion": "angry"}, {"rate": True}, {"rate": "1.0"},
    {"rate": float("nan")}, {"pitch": float("inf")}, {"pitch": .5},
    {"rate": 1.13}, {"rate": 10 ** 1000}, {"rate": .89}, {"volume": True}, {"volume": 50.5},
    {"volume": 61}, {"instruction": []}, {"instruction": "a" * 513},
    {"source": ""}, {"source": {}},
])
def test_style_rejects_invalid_types_and_nonconservative_values(kwargs):
    with pytest.raises(ValueError):
        SpeechStyle(**kwargs)


@pytest.mark.parametrize("language", ["zh", "yue", "en", "ja", "ko", "fr", "de", "es", "ar"])
def test_language_whitelist(language):
    assert choose_speech_style(language=language).language == language


@pytest.mark.parametrize("dialect,label", [
    ("mandarin", "普通话"), ("sichuan", "四川话"), ("henan", "河南话"),
    ("shaanxi", "陕西话"), ("cantonese", "粤语"),
])
def test_dialect_instruction_is_fixed_and_not_spoken_text(dialect, label):
    style = choose_speech_style(dialect=dialect, emotion="playful")
    assert label in style.instruction
    params = command("run-task", "task", voice="keep", style=style)["payload"]["parameters"]
    assert params["instruction"] == style.instruction
    assert params["voice"] == "keep" and params["sample_rate"] == 24000
    assert params["rate"] == style.rate and params["pitch"] == style.pitch
    assert "speech_rate" not in params and "pitch_rate" not in params
    assert command("continue-task", "task", text="你好")["payload"] == {"input": {"text": "你好"}}


@pytest.mark.parametrize("input_emotion", ["angry", "sad", "fearful"])
def test_distress_is_gently_received_not_mirrored(input_emotion):
    style = choose_speech_style(emotion="sarcastic", input_emotion=input_emotion)
    assert style.emotion in {"warm", "calm"}
    assert "嘲讽" not in style.instruction and "暴怒" not in style.instruction
    assert style.rate >= .9 and style.pitch >= .95 and style.volume == 50


def test_serious_context_suppresses_sarcasm():
    assert choose_speech_style(emotion="sarcastic", serious=True).emotion == "serious"


def test_unknown_intent_falls_back_without_guessed_expression():
    assert choose_speech_style(emotion="unverified").emotion == "neutral"


def test_default_wire_sends_only_base_parameters_and_a_safe_volume():
    # 11-20: Chinese with no instruction sometimes came back as a bare “哦”; never send none.
    assert command("run-task", "task", voice="keep")["payload"]["parameters"] == {
        "text_type": "PlainText", "voice": "keep", "format": "pcm",
        "sample_rate": 24000, "enable_ssml": False, "volume": MAX_VOLUME,
        "instruction": NEUTRAL_INSTRUCTION,
    }
    english = command("run-task", "task", voice="keep", style=SpeechStyle(language="en"))
    assert not english["payload"]["parameters"].get("instruction")
    toned = command("run-task", "task", voice="keep", style=SpeechStyle(instruction="声音明亮轻快。"))
    assert toned["payload"]["parameters"]["instruction"] == "声音明亮轻快。"


@pytest.mark.parametrize("kwargs", [
    {"rate": True}, {"rate": float("nan")}, {"pitch": float("-inf")},
    {"rate": 2.1}, {"pitch": .49}, {"volume": 101}, {"volume": 50.5},
    {"instruction": 42}, {"style": {}}, {"style": SpeechStyle(), "rate": 1.1},
])
def test_adapter_validates_only_known_parameters(kwargs):
    with pytest.raises(ValueError):
        command("run-task", "task", **kwargs)


def test_tts_volume_stays_below_the_clipping_range():
    def volume(**kwargs):
        return command("run-task", "task", **kwargs)["payload"]["parameters"]["volume"]

    assert MAX_VOLUME < 50
    assert volume() == MAX_VOLUME
    assert volume(volume=56) == volume(style=SpeechStyle(volume=60)) == MAX_VOLUME
    assert volume(volume=44) == 44


def test_adapter_raw_official_bounds_and_non_run_rejection():
    params = command("run-task", "task", instruction="自然", rate=.5, pitch=2., volume=100)["payload"]["parameters"]
    assert (params["rate"], params["pitch"], params["volume"]) == (.5, 2., MAX_VOLUME)
    with pytest.raises(ValueError):
        command("continue-task", "task", text="你好", rate=1.1)


@async_test
async def test_style_freezes_once_before_run_task_and_does_not_leak_after_cancel():
    robot, publisher, events, calls = FakeRobot(), FakePublisher(), [], []
    current = [choose_speech_style(dialect="henan", emotion="playful")]

    def provider(turn_id, identity):
        calls.append((turn_id, dict(identity)))
        identity["generation"] = -1  # callback must not mutate output identity
        return current[0]

    output = SpeechOutput(robot, publisher, url="wss://example.test/tts", key="fake",
                          voice="keep", socket_factory=FakeTts, first_chars=2,
                          style_provider=provider, event=lambda kind, **data: events.append((kind, data)))
    try:
        identity = robot.session_state()
        await output.feed("one", identity, "你好")
        for _ in range(100):
            if any(kind == "tts.run_task" for kind, _ in events):
                break
            await asyncio.sleep(.001)
        current[0] = choose_speech_style(dialect="sichuan", emotion="serious")
        await output.feed("one", identity, "今天好吗。")
        await output.finish("one")
        await asyncio.wait_for(output.worker, 1)
        assert output.error is None
        assert [turn for turn, _ in calls] == ["one"]
        assert output.snapshot()["speech_style"]["dialect"] == "henan"
        assert output.snapshot()["run_to_first_pcm_ms"] >= 0
        kinds = [kind for kind, _ in events]
        assert kinds.index("tts.style.locked") < kinds.index("tts.run_task") < kinds.index("tts.first_audio")
        task = FakeTts.instances[-1]
        run = [packet for packet in task.sent if packet["header"]["action"] == "run-task"]
        assert len(run) == 1 and "河南话" in run[0]["payload"]["parameters"]["instruction"]
        assert "四川话" not in str(task.sent)
        assert "instruction" not in str([p for p in task.sent if p["header"]["action"] == "continue-task"])
        await output.cancel("interrupted")
        assert output.snapshot()["speech_style"] is None
        await output.feed("two", identity, "再见。")
        await output.finish("two")
        await asyncio.wait_for(output.worker, 1)
        assert [turn for turn, _ in calls] == ["one", "two"]
        assert output.snapshot()["speech_style"]["dialect"] == "sichuan"
    finally:
        await output.close()


@async_test
async def test_absent_style_provider_preserves_original_run_task():
    robot = FakeRobot()
    output = SpeechOutput(robot, FakePublisher(), url="wss://example.test/tts", key="fake",
                          voice="keep", socket_factory=FakeTts)
    try:
        await output.feed("one", robot.session_state(), "你好。")
        await output.finish("one")
        await asyncio.wait_for(output.worker, 1)
        assert output.snapshot()["speech_style"] is None
        assert FakeTts.instances[-1].sent[0] == command("run-task", FakeTts.instances[-1].sent[0]["header"]["task_id"], voice="keep")
    finally:
        await output.close()


@pytest.mark.parametrize("emotion", ["neutral", "warm", "playful", "sarcastic", "curious", "serious", "sad", "excited", "calm"])
def test_every_expression_stays_conservative(emotion):
    style = choose_speech_style(emotion=emotion)
    assert style.emotion == emotion
    assert .9 <= style.rate <= 1.12 and .95 <= style.pitch <= 1.05
    assert style.volume == 50


def test_cantonese_uses_documented_hint_not_unknown_yue_wire_value():
    style = choose_speech_style(language="yue")
    params = command("run-task", "task", style=style)["payload"]["parameters"]
    assert params["language_hints"] == ["zh"]
    assert "粤语" in params["instruction"]
    english = choose_speech_style(language="en", dialect="henan")
    assert english.dialect == "unknown"
    assert command("run-task", "task", style=english)["payload"]["parameters"]["language_hints"] == ["en"]


@async_test
async def test_generation_change_during_open_does_not_lock_or_send_stale_style():
    opened, release, calls = asyncio.Event(), asyncio.Event(), []

    class SlowOpen(FakeTts):
        async def open(self):
            opened.set()
            await release.wait()
            return self

    robot = FakeRobot()
    output = SpeechOutput(robot, FakePublisher(), url="wss://example.test/tts", key="fake",
                          voice="keep", socket_factory=SlowOpen,
                          style_provider=lambda *args: calls.append(args) or SpeechStyle())
    try:
        await output.feed("stale", robot.session_state(), "你好。")
        await asyncio.wait_for(opened.wait(), 1)
        robot.generation += 1
        release.set()
        await asyncio.wait_for(output.worker, 1)
        assert calls == []
        assert output.snapshot()["speech_style"] is None
        assert SlowOpen.instances[-1].sent == []
        assert SlowOpen.instances[-1].closed
    finally:
        await output.close()


@async_test
async def test_bad_provider_value_is_diagnosed_without_sending_cloud_parameters():
    events = []
    robot = FakeRobot()
    output = SpeechOutput(robot, FakePublisher(), url="wss://example.test/tts", key="fake",
                          voice="keep", socket_factory=FakeTts, style_provider=lambda *_: {"rate": 7},
                          event=lambda kind, **data: events.append((kind, data)))
    try:
        await output.feed("bad", robot.session_state(), "你好。")
        await output.finish("bad")
        await asyncio.wait_for(output.worker, 1)
        assert "SpeechStyle or None" in output.error
        assert FakeTts.instances[-1].sent == []
        assert output.snapshot()["speech_style"] is None
        assert any(kind == "tts.error" for kind, _ in events)
    finally:
        await output.close()


@pytest.mark.parametrize("language", ["hi", "tr", "uk"])
def test_asr_language_not_supported_as_tts_hint_still_builds_valid_task(language):
    style = choose_speech_style(language=language, source="asr_language")
    assert style.language == language
    params = command("run-task", "task", style=style)["payload"]["parameters"]
    assert "language_hints" not in params
    assert params["rate"] == 1. and params["voice"] == ""


@pytest.mark.parametrize("language,dialect", [
    ("en", "henan"), ("ja", "mandarin"), ("uk", "cantonese"),
    ("yue", "sichuan"), ("yue", "mandarin"),
])
def test_style_constructor_rejects_language_dialect_mismatch(language, dialect):
    with pytest.raises(ValueError, match="dialect"):
        SpeechStyle(language=language, dialect=dialect)


@pytest.mark.parametrize("source", ["asr_language", "chat_preference", "robot_preference",
                                   "llm_inferred", "llm_early", "explicit_user"])
def test_runtime_source_labels_are_preserved_not_enumerated(source):
    assert choose_speech_style(source=source).source == source


@async_test
async def test_unsupported_hint_diagnoses_and_keeps_speech_pcm_running():
    robot, publisher, events = FakeRobot(), FakePublisher(), []
    style = choose_speech_style(language="hi", source="asr_language")
    output = SpeechOutput(robot, publisher, url="wss://example.test/tts", key="fake",
                          voice="keep", socket_factory=FakeTts,
                          style_provider=lambda *_: style,
                          event=lambda kind, **data: events.append((kind, data)))
    try:
        await output.feed("hindi", robot.session_state(), "नमस्ते।")
        await output.finish("hindi")
        await asyncio.wait_for(output.worker, 1)
        assert output.error is None and output.samples > 0
        assert output.snapshot()["speech_style"]["language"] == "hi"
        assert any(kind == "tts.language_hint.unsupported" and data["language"] == "hi"
                   for kind, data in events)
        assert "language_hints" not in FakeTts.instances[-1].sent[0]["payload"]["parameters"]
    finally:
        await output.close()


SAVAGE = PersonaTone(instruction="语气里满是不屑和嘲讽。", rate=1.08, pitch=1.02, volume=54)


def test_persona_tone_is_the_base_and_turn_emotion_an_accent():
    style = apply_persona_tone(
        choose_speech_style(emotion="sarcastic", source="llm_early", delivery="contextual"), SAVAGE)
    assert style.instruction.startswith("语气里满是不屑和嘲讽。")
    assert "这一句再带一点调侃的情绪" in style.instruction
    # The generic sarcastic wording would tame a savage personality.
    assert "避免刻薄" not in style.instruction
    assert (style.rate, style.pitch, style.volume) == (1.08, 1.02, 54)
    assert style.source == "llm_early" and style.emotion == "sarcastic"


def test_persona_tone_shifts_with_emotion_within_limits():
    excited = apply_persona_tone(choose_speech_style(emotion="excited"), SAVAGE)
    assert excited.rate == 1.12 and excited.pitch == 1.04  # 1.08+0.06 clamps to the cap
    calm = apply_persona_tone(choose_speech_style(emotion="sad"),
                              PersonaTone(instruction="轻柔。", rate=.92, pitch=.96))
    assert calm.rate == .9 and calm.pitch == .95
    neutral = apply_persona_tone(choose_speech_style(), SAVAGE)
    assert "这一句再带" not in neutral.instruction
    dialect = apply_persona_tone(choose_speech_style(dialect="sichuan"), SAVAGE)
    assert dialect.instruction.startswith("请使用自然四川话。语气里满是")


def test_explicit_request_and_serious_context_skip_the_persona_tone():
    explicit = choose_speech_style(emotion="warm", source="explicit_user")
    assert apply_persona_tone(explicit, SAVAGE) is explicit
    serious = choose_speech_style(emotion="playful", serious=True)
    assert apply_persona_tone(serious, SAVAGE) is serious
    assert apply_persona_tone(explicit, None) is explicit


@pytest.mark.parametrize("fields", [
    {"instruction": "快" * 201}, {"rate": 1.2}, {"pitch": .9}, {"volume": 61}, {"volume": 50.0},
    {"rate": True}, {"instruction": None},
])
def test_persona_tone_rejects_values_outside_tts_policy(fields):
    with pytest.raises(ValueError):
        PersonaTone(**fields)


def test_every_dialect_a_cloned_voice_speaks_has_an_instruction():
    for key, name in CHINESE_DIALECTS.items():
        assert choose_speech_style(dialect=key).instruction.startswith(f"请使用自然{name}。")


def test_a_dialect_request_keeps_the_personality_and_names_it():
    tone = PersonaTone(instruction="语气里满是不屑和嘲讽。", label="毒舌")
    asked = choose_speech_style(dialect="dongbei", source="explicit_user", delivery="contextual")
    style = apply_persona_tone(asked, tone)
    assert style.instruction.startswith("请使用自然东北话。语气里满是不屑和嘲讽。")
    assert style.tone == "毒舌"
    warm = choose_speech_style(emotion="warm", source="explicit_user", delivery="contextual")
    assert apply_persona_tone(warm, tone) == warm  # a tone the user asked for still wins


def test_a_cloned_voice_keeps_the_model_it_was_cloned_for():
    old = command("run-task", "t", voice="qwen-audio-3.0-tts-flash-annie-x", model="qwen-audio-3.1-tts-plus")
    assert old["payload"]["model"] == "qwen-audio-3.0-tts-flash"
    v31 = command("run-task", "t", voice="qwen-audio-3.1-tts-plus-annie-x", model="qwen-audio-4-tts")
    assert v31["payload"]["model"] == "qwen-audio-3.1-tts-plus"
    assert v31["payload"]["parameters"]["instruction"]  # 3.1 keeps the short-sentence guard
    v4 = command("run-task", "t", voice="qwen-audio-4-tts-annie-x", model="qwen-audio-3.1-tts-plus")
    assert v4["payload"]["model"] == "qwen-audio-4-tts"
    assert "instruction" not in v4["payload"]["parameters"]
    assert v4["payload"]["parameters"]["volume"] == 48
    v4_styled = command("run-task", "t", voice="longanhuan_v4", model="qwen-audio-4-tts",
                        instruction="轻快地说", volume=55)
    assert v4_styled["payload"]["model"] == "qwen-audio-4-tts"
    assert v4_styled["payload"]["parameters"]["instruction"] == "轻快地说"
    assert v4_styled["payload"]["parameters"]["volume"] == 48
    system = command("run-task", "t", voice="longanhuan_v3.1", model="qwen-audio-3.1-tts-plus")
    assert system["payload"]["model"] == "qwen-audio-3.1-tts-plus"
    assert command("run-task", "t", voice="longanhuan_v3.1")["payload"]["model"] == "qwen-audio-3.1-tts-plus"
    with pytest.raises(ValueError):
        command("run-task", "t", voice="longanhuan_v3.1", model="qwen-tts-latest")
