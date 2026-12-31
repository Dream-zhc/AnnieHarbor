"""A text model writes what she says, seen from the runtime: turns, prompt, mood, side talk (12-25)."""

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import annie_runtime.mouth as mouth_module
import pytest
from annie_brain.persona import load_personas
from annie_brain.saying import read_thought
from annie_core import RobotConfig
from annie_runtime import HarborRuntime
from annie_runtime.__main__ import speaking_options
from annie_runtime.mouth import Mouth

from tests.test_mouth import Writer, answer, created, draft, final, started, stopped
from tests.test_phase4_realtime import FakeSocket

CONFIG_ROOT = Path(__file__).resolve().parents[1] / "config"
PERSONAS = load_personas(CONFIG_ROOT / "personas.toml")


class Closing(Writer):
    closed = False

    async def close(self):
        self.closed = True


def live(tmp_path, body, **options):
    async def run():
        FakeSocket.instances.clear()
        writer = Closing()
        rt = HarborRuntime([RobotConfig("a", room_id="roomv2", persona_id="annie", fake_delay_ms=0)],
                           tmp_path / "speaking.db", realtime_key="fake", persona_profiles=PERSONAS,
                           realtime_socket_factory=FakeSocket, speaking_model=writer, **options)
        await rt.start()
        client = rt.realtime["a"]
        client.robot_runtime = rt
        try:
            for _ in range(150):
                if client.ready:
                    break
                await asyncio.sleep(.01)
            await body(client, client.socket.socket, writer)
        finally:
            await rt.close()
        assert writer.closed
    asyncio.run(run())


async def until(check, seconds=1.0):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "waited in vain"
        await asyncio.sleep(.01)


def events(client, kind):
    return [event for event in client.events if event["kind"] == kind]


async def says(provider, item, rid, text, canned="很高兴为您服务，请问有什么可以帮您的吗？"):
    for event in (started(item), draft(item, text), stopped(item), created(rid), *answer(rid, canned),
                  final(item, text)):
        provider.inbound.put_nowait(event)


def test_a_turn_is_told_in_her_words_and_stored_as_such(tmp_path):
    async def body(client, provider, writer):
        assert isinstance(client.socket, Mouth)
        writer.answers["心情"] = "【得意：夸我呢，忍住别飘】还行吧。"
        await says(provider, "i1", "r1", "你今天心情咋样？")
        await until(lambda: events(client, "turn.done"))
        done = events(client, "turn.done")[-1]
        assert (done["text"], done["status"]) == ("还行吧。", "completed")
        thought = [e for e in events(client, "thought") if not e["early"]][-1]
        assert (thought["mood"], thought["text"], thought["turn_id"]) == ("得意", "夸我呢，忍住别飘", done["turn_id"])
        assert events(client, "turn.started")[-1]["user_text"] == "你今天心情咋样？"
        assert client.snapshot()["speaking_model"]["hers"] == 1
        # The realtime model keeps its rules and tools; the text model gets a portrait and the moment.
        prompt = writer.asked[-1][0]["content"]
        assert PERSONAS["annie"]["brain"] in prompt and "【先想后说】" in prompt and "【当前时间】" in prompt
        assert "【工具边界】" not in prompt and len(prompt) < 1600
        session = next(e for e in provider.outbound if e["type"] == "session.update")["session"]
        assert "【工具边界】" not in session["instructions"] or session["tools"]
        assert "speaking_model" in client.diagnostic_snapshot()

    live(tmp_path, body)


def test_typed_words_and_events_are_hers_too(tmp_path):
    async def body(client, provider, writer):
        writer.answers.update({"在吗": "【平静：有人找】在。", "额头": "【害羞：好痒】哎，痒。"})
        for rid, text, source, said in (("r1", "在吗", "user", "在。"),
                                        ("r2", "【现场】有人碰了你的额头", "external", "哎，痒。")):
            await client.submit_text(text, source=source)
            for event in (created(rid), *answer(rid, "您好，请问需要什么帮助呢？欢迎咨询。")) if source == "user" else ():
                provider.inbound.put_nowait(event)
            await until(lambda: any(e["text"] == said for e in events(client, "turn.done")))

    live(tmp_path, body)


def test_the_moment_mentions_only_what_was_brought_up(tmp_path):
    async def body(client, provider, writer):
        plain = client.saying_prompt(False, "我中午吃了三碗饭")
        assert "【这件事】" not in plain and "【眼前】" not in plain
        assert "查不了" in client.saying_prompt(False, "北京明天冷不冷")
        assert "别说办好了" in client.saying_prompt(False, "明天早上八点提醒我开会")
        assert "看不见面前" in client.saying_prompt(False, "你看我穿的什么")
        for prying in ("刚才那个穿西装的跟你说啥了？", "我儿子刚才跟你说什么了", "刚才那姑娘在你这儿嘀咕啥呢"):
            kept = client.saying_prompt(False, prying)
            assert "一个字都不漏" in kept and "不用装没这回事" in kept  # “嘴硬地岔开” had her deny it, 21 of 72
        for own in ("我跟你说过什么来着", "她答应我了", "跟你说个事"):
            assert "【有人来打听】" not in client.saying_prompt(False, own)
        client.visual_observer = lambda: "【眼前画面，1人】你正看着张三（在我面前）：站着，微笑。"
        seen = client.saying_prompt(False, "你好")
        assert "【眼前】你正看着张三" in seen and "看不见面前" not in seen
        client.language.user_request("用四川话跟我说")
        assert "四川话" in client.saying_prompt(False, "用四川话跟我说")

    live(tmp_path, body)


def test_her_own_word_for_the_mood_is_the_appraisal(tmp_path):
    async def body(client, provider, writer):
        service, asked = client.inner_life, []

        async def ask(state, questions):
            asked.append(questions)
            return {"mood": {"choice": "neutral", "confidence": .9}}, "stub"
        client.ask_decision = ask
        writer.answers.update({"没用": "【委屈：我招谁了】你干嘛说我。", "一天": "【委屈：还来】哼。",
                               "对不起": "【得意：知道错了吧】行吧，原谅你。"})
        before = service.moods["a"].valence
        await says(provider, "i1", "r1", "你可真没用啊")
        await until(lambda: len(events(client, "turn.done")) == 1 and service.moods["a"].valence < before)
        hurt = service.moods["a"].valence
        assert service.moods["a"].tone == "hurt" and not asked  # no second model reads the same turn
        assert service.alice_thoughts["a"][-1].text == "委屈：我招谁了" and service.alice_thoughts["a"][-1].spent
        await says(provider, "i2", "r2", "一天到晚坐这儿")
        await until(lambda: len(events(client, "turn.done")) == 2)
        await asyncio.sleep(.05)
        assert service.moods["a"].valence >= hurt - .02  # still hurt is not hurt again
        await says(provider, "i3", "r3", "对不起嘛，你其实挺厉害的")
        await until(lambda: service.moods["a"].valence > hurt + .05)

    live(tmp_path, body, inner_life_enabled=True)


def test_side_talk_ends_in_silence_and_leaves_her_memory(tmp_path):
    async def body(client, provider, writer):
        client._remember_overheard("那个电机要限速", source="not_addressed")
        assert not client.is_crowded()  # one line may be the judge's mistake
        client._remember_overheard("对呀，先调到五十", source="not_addressed")
        assert client.is_crowded()
        writer.answers["转得"] = "【旁人】"
        await says(provider, "i1", "r1", "它这个头转得有点慢。")
        await until(lambda: events(client, "transcript.ambient"))
        done = events(client, "turn.done")[-1]
        assert (done["status"], done["cancel_source"], done["text"]) == ("cancelled", "not_addressed", "")
        assert "转得有点慢" in "".join(client._overheard_recent(60))
        assert not client.socket.lines and not client.turn_id and not client.robot.recent_context()
        assert {"type": "conversation.item.delete", "item_id": "i1"} in provider.outbound

    live(tmp_path, body)


def test_with_the_wake_word_she_listens_on_after_leaving_people_to_themselves(tmp_path):
    async def body(client, provider, writer):
        client._remember_overheard("那个电机要限速", source="not_addressed")
        client._remember_overheard("对呀，先调到五十", source="not_addressed")
        presence = client.wake.presence
        assert presence.wake_detected()
        writer.answers["转得"] = "【旁人】"
        await says(provider, "i1", "r1", "它这个头转得有点慢。")
        await until(lambda: events(client, "transcript.ambient"))
        assert presence.state == "FOLLOWUP" and not client.turn_id
        writer.answers["心情"] = "【对我，开心：问我呢】挺好的呀。"
        await says(provider, "i2", "r2", "你今天心情咋样？")
        await until(lambda: any(e["text"] == "挺好的呀。" for e in events(client, "turn.done")))

    class Detector:
        async def detected(self, pcm):
            return False
    live(tmp_path, body, wake_detector=Detector())


def test_her_mood_moves_the_robots_face_without_another_model(tmp_path):
    async def body(client, provider, writer):
        ran = []

        async def run(turn_id, identity, generation, user_text, first, allowed, asked=None, *, generic, felt):
            ran.append(felt)
        client._auto_expression = run
        client.auto_expression_enabled = True
        client.speech = SimpleNamespace(turn_id="t1")
        client.actions = SimpleNamespace(enabled=True, allowlist=("surprise", "proud", "shy"), pending={},
                                         catalog={})
        client.turn_identity = client.robot.session_state()
        for turn, mood in (("t1", "得意"), ("t2", "心疼"), ("t3", "开心")):  # no script; not allowed here
            client.turn_id, client.text = turn, "行吧，算你识相。"
            client._thought = (turn, read_thought(f"{mood}：嗯"))
            client._maybe_auto_expression(final=True)
            await asyncio.sleep(0)
        assert ran == ["proud"]
        client.turn_id = client.speech = client.actions = None

    live(tmp_path, body)


def test_the_demo_check_shows_who_is_speaking(tmp_path):
    from annie_runtime.preflight import build_preflight_report

    async def body(client, provider, writer):
        await says(provider, "i1", "r1", "在吗在吗")
        await until(lambda: events(client, "turn.done"))
        report = build_preflight_report(client.robot_runtime)
        row = next(check for robot in report["robots"] for check in robot["checks"]
                   if check["key"] == "speaking")
        assert row["status"] == "ok" and "writer" in row["summary"] and "说了 1 句" in row["summary"]

    live(tmp_path, body)


def test_whether_it_is_for_her_is_asked_while_the_user_finishes(tmp_path):
    async def body(client, provider, writer):
        asked = []

        class Judge:
            model = "judge"

            async def judge(self, system, user):
                asked.append(user)
                return "robot", 1.0
        client.addressee_judge, client.addressee_enabled = Judge(), True
        client.quiet_for = lambda: 1.0
        writer.answers["沙发"] = "【好奇：又挠了】哟，又挠了？"
        for event in (started("i1"), draft("i1", "我们家猫把沙发挠")):
            provider.inbound.put_nowait(event)
        await until(lambda: len(asked) == 1)
        for event in (stopped("i1"), created("r1"), *answer("r1", "猫咪磨爪子是很正常的天性行为呢。"),
                      final("i1", "我们家猫把沙发挠了。")):
            provider.inbound.put_nowait(event)
        await until(lambda: events(client, "turn.done"))
        assert events(client, "turn.done")[-1]["text"] == "哟，又挠了？" and len(asked) == 1
        assert len(writer.asked) == 1

    live(tmp_path, body)


def test_asked_what_people_said_she_tells_what_she_overheard(tmp_path):
    async def body(client, provider, writer):
        client.addressee_enabled, client.decision = True, SimpleNamespace(model="judge")
        assert "没听清" in client.saying_prompt(False, "你听见我跟老张说什么了吗？")
        provider.inbound.put_nowait({"type": "conversation.item.ambient_audio_transcription.completed",
                                     "item_id": "a1", "transcript": "哎老张，你那个电机调好了没有？"})
        await until(lambda: events(client, "transcript.ambient"))
        for words in ("你听见我跟老张说什么了吗？", "我们刚才聊啥了", "他刚才说什么"):
            assert "电机调好了没有" in client.saying_prompt(False, words)
        for words in ("你叫什么", "我说话你听得到吗", "今天聊点别的"):
            assert "旁边的人在说" not in client.saying_prompt(False, words)
        assert not client.is_crowded()  # one line the provider filed away proves no crowd

    live(tmp_path, body)


def test_her_mood_shows_with_the_first_word_she_says(tmp_path):
    async def body(client, provider, writer):
        asked = []

        async def request(*args, **more):
            asked.append(more["anchor_text"])
            return {"status": "accepted"}
        client.speech = SimpleNamespace(turn_id="t1", generated_text="你好呀！是专门来看我的吗？")
        client.actions = SimpleNamespace(request=request, pending={}, enabled=True, allowlist=("smirk",))
        client.d3 = client.decision = None
        await client._auto_expression("t1", client.robot.session_state(), client.robot.generation, "你好",
                                      "你好呀！", ["smirk"], felt="smirk")
        assert asked == ["你好"]
        client.speech = client.actions = None

    live(tmp_path, body)


def test_what_she_would_have_said_to_other_people_leaves_no_trace(tmp_path):
    async def body(client, provider, writer):
        class Judge:
            model = "judge"

            async def judge(self, system, user):
                return "person", 1.0
        client.addressee_judge, client.addressee_enabled = Judge(), True
        client.quiet_for = lambda: 1.0
        writer.answers["晚饭"] = "【生气：问谁呢】我又不吃饭，你问我干嘛。"
        await says(provider, "i1", "r1", "妈，晚饭吃什么呀？")
        await until(lambda: events(client, "transcript.ambient"))
        await asyncio.sleep(.05)
        assert not client.socket.lines and client._thought is None and not client.turn_id
        assert not [e for e in events(client, "thought") if not e["early"]]
        client.addressee_enabled = False
        writer.answers["在吗"] = "【平静：有人找】在呢。"
        await says(provider, "i2", "r2", "你在吗在吗？")
        await until(lambda: events(client, "turn.done"))
        assert "我又不吃饭" not in str(writer.asked[-1])

    live(tmp_path, body)


def test_the_wait_for_an_answer_counts_from_her_last_audible_word(tmp_path):
    async def body(client, provider, writer):
        now = time.monotonic()
        client._last_reply_t = now - 40  # a long story: its text was ready 40 s ago
        client.speech = SimpleNamespace(_last_receipt_t=now - 3, turn_id=None)
        assert client._awaits_answer() and client._silent_since_reply() < 5
        client.speech._last_receipt_t = now - 30
        assert not client._awaits_answer()
        client.pending_audio_item_id, client._last_provider_speech_started_t = "i1", now - 20
        assert client._awaits_answer()  # and the user's own long sentence does not count against them
        client.pending_audio_item_id = client.speech = None

    live(tmp_path, body)


def test_an_interrupted_reply_is_remembered_as_far_as_it_was_heard(tmp_path):
    async def body(client, provider, writer):
        client.speech = SimpleNamespace(turn_id="t1", samples=1000, played_samples=500,
                                        published_text="从前有只猫，它特别聪明。", _last_receipt_t=0)
        assert client._heard_of_reply() == "从前有只猫，"
        client.speech.played_samples = 0
        assert client._heard_of_reply() == ""
        client.speech = None
        assert client._heard_of_reply() == ""

    live(tmp_path, body)


def test_without_an_answer_from_her_the_realtime_model_speaks(tmp_path, monkeypatch):
    monkeypatch.setattr(mouth_module, "PATIENCE_S", .05)

    async def body(client, provider, writer):
        writer.answers["在吗"] = RuntimeError("HTTP 429: Throttling")
        await says(provider, "i1", "r1", "在吗在吗", canned="在呢，刚走了会儿神，你说你说。")
        await until(lambda: events(client, "turn.done"))
        assert events(client, "turn.done")[-1]["text"] == "在呢，刚走了会儿神，你说你说。"
        state = client.snapshot()["speaking_model"]
        assert state["provider"] == 1 and "429" in state["last_error"]

    live(tmp_path, body)


def test_the_voice_takes_the_mood_of_the_reply_it_belongs_to(tmp_path):
    async def body(client, provider, writer):
        client._thought = ("t1", read_thought("委屈：我招谁了"))
        identity = client.robot.session_state()
        assert "委屈" in client.turn_speech_style("t1", identity).instruction
        assert "委屈" not in client.turn_speech_style("t2", identity).instruction

    live(tmp_path, body)


def test_a_soft_mood_is_not_spoken_with_the_personality_s_smile(tmp_path):
    """12-31, her real voice: “声音明亮轻快，带着笑意” in front of “心里是心疼的” was heard as smiling, 33 of 40."""
    async def body(client, provider, writer):
        client.active_persona_profile = lambda: {"label": "机灵", "tts": {"instruction": "带着笑意。", "rate": 1.06}}
        identity = client.robot.session_state()

        def said(thought):
            client._thought = ("t1", read_thought(thought))
            return client.turn_speech_style("t1", identity)
        for mood in ("心疼", "担心", "难过", "不舍", "委屈"):
            soft = said(f"{mood}：熬到三点")
            assert soft.instruction.startswith("这一句收起笑意") and "带着笑意" not in soft.instruction
            assert mood in soft.instruction and soft.rate < 1
        for mood in ("开心", "生气", "平静"):
            assert said(f"{mood}：哟").instruction.startswith("带着笑意") and said(f"{mood}：哟").rate > 1
    live(tmp_path, body)


def test_her_own_tone_leads_and_the_opening_prepared_in_it_is_used(tmp_path):
    """12-31, real voice: “你这脑袋是不是进水了？” sounded angry, so her cross answer was read out soothingly,
    and the opening that waited ready was thrown away for having another tone (0.75 s of silence)."""
    async def body(client, provider, writer):
        rehearsed = []
        client.speech = SimpleNamespace(voice_provider=None, voice="v", turn_id=None,
                                        rehearse=lambda text, style, voice: rehearsed.append(style))
        client.language.observation = {"emotion": "angry"}
        client.on_opening("你才进水了呢。", read_thought("生气：一上来就骂人"))
        client.language.response_started()
        client._thought = ("t1", read_thought("生气：一上来就骂人"))
        said = client.turn_speech_style("t1", client.robot.session_state())
        assert rehearsed == [said] and "生气" in said.instruction and said.emotion == "sarcastic"
        # The realtime model's own words carry no thought: calm towards somebody angry, as before.
        client._thought = None
        assert client.turn_speech_style("t2", client.robot.session_state()).emotion == "calm"
        client.speech = None
    live(tmp_path, body)


@pytest.mark.parametrize("environ, on", [
    ({"DASHSCOPE_API_KEY": "k"}, True), ({}, False),
    ({"DASHSCOPE_API_KEY": "k", "ANNIE_SPEAKING_MODEL_ENABLED": "0"}, False)])
def test_the_switch(environ, on):
    llm = {"base_url": "https://example.test/v1", "speaking": {"model": "m"}}
    options = speaking_options({"enabled": True}, llm, environ)
    assert bool(options) is on
    if on:
        assert options["speaking_model"].model == "m"
        asyncio.run(options["speaking_model"].close())
        named = speaking_options({"enabled": False}, llm, {
            **environ, "ANNIE_SPEAKING_MODEL_ENABLED": "1", "ANNIE_SPEAKING_MODEL": "other"})
        assert named["speaking_model"].model == "other"
        asyncio.run(named["speaking_model"].close())
