"""What she says: the portrait, the thought before every line, and what the transcript may lack."""

from pathlib import Path

import pytest
from annie_brain.persona import ask_and_length_hint, load_personas
from annie_brain.saying import (
    MOODS,
    NEW_COMPANY,
    ThoughtStream,
    instructions,
    opening,
    portrait,
    read_thought,
    remembered,
    same_words,
    tool_note,
    understood,
)
from annie_core.speech_style import SpeechStyle, with_mood

CONFIG = Path(__file__).resolve().parents[1] / "config/personas.toml"


def split(text, size):
    stream = ThoughtStream()
    said = "".join(stream.feed(text[i:i + size]) for i in range(0, len(text), size))
    return stream.thought, said


@pytest.mark.parametrize("size", [1, 2, 5, 99])
def test_the_thought_is_never_said_however_the_text_arrives(size):
    thought, said = split("【得意：夸我呢，忍住别飘】 [giggles]一般般吧。", size)
    assert (thought.mood, thought.text) == ("得意", "夸我呢，忍住别飘")
    assert said == "[giggles]一般般吧。"
    # A second thought in mid-reply is no more hers to say than the first; the first one counts.
    thought, said = split("【好奇：谁啊】你好呀。【开心：来人了】坐会儿？", size)
    assert thought.mood == "好奇" and said == "你好呀。坐会儿？"
    # Forgotten altogether: the words still come out at once.
    assert split("你好呀。", size) == (None, "你好呀。")


def test_a_thought_that_never_closes_does_not_leak():
    _, said = split("【" + "想" * 200 + "。你好", 3)
    assert "想" not in said


def test_moods_are_read_from_the_closed_list():
    assert read_thought("对我，心疼：听着就累").mood == "心疼"
    assert read_thought("舍不得：这就走啦").mood == "不舍"
    assert read_thought("有点开心｜来人了").mood == "开心"
    unknown = read_thought("这人怎么回事")
    assert (unknown.mood, unknown.text) == ("平静", "这人怎么回事")
    assert read_thought("旁人").aside and not read_thought("对我，无奈：又来").aside
    assert all(read_thought(f"{mood}：嗯").mood == mood for mood in MOODS)


@pytest.mark.parametrize("draft, final, same", [
    ("你今天心情咋样啊", "你今天心情咋样啊？", True),   # punctuation only
    ("方案都改第8版", "方案都改第八版了。", True),       # digits and a missing 了
    ("能识别出颜色", "能识别出颜色吗？", True),          # already read as a question
    ("你吃饭了", "你吃饭了吗？", False),                 # a statement turned into a question
    ("北京明天冷", "北京明天冷不冷？", False),
    ("今天看着有点", "今天看着有点傻。", False),
    ("你能够", "你能干嘛？", False),
    ("", "你好", False),
])
def test_which_unfinished_transcripts_she_may_answer(draft, final, same):
    assert same_words(draft, final) is same


@pytest.mark.parametrize("draft, final, reply, got", [
    ("那你给我讲个笑", "那你给我讲个笑话。", "行吧，听好了。", True),
    ("你今天心情早样啊", "你今天心情咋样啊？", "还行吧。", True),       # one misheard
    ("你今天看着有点", "你今天看着有点傻。", "有点什么？", False),       # she did not get it, and says so
    ("你今天看着有点", "你今天看着有点傻。", "话别说一半呀。", False),
    ("你吃饭了", "你吃饭了没？", "我不吃饭。", False),                   # turned into a question
    ("北京明天冷", "北京明天冷不冷？", "冷就多穿点。", False),
    ("那咱俩", "那咱俩和好吧。", "咱俩怎么了。", False),                 # two characters: too much
    ("讲个笑", "讲个笑话。", "", False),                                 # nothing thought out yet
    ("你听", "你听歌", "听着呢。", False),
])
def test_one_missing_character_costs_no_second_thought(draft, final, reply, got):
    assert understood(draft, final, reply) is got


def test_her_voice_starts_on_whole_sentences_only():
    assert opening("哟，又挠") is None
    assert opening("哟，又挠了？挠成啥") == "哟，又挠了？"
    assert opening("嗯。") is None and opening("嗯。", done=True) == "嗯。"
    assert opening("[snorts]") is None and opening("[snorts]", done=True) is None
    long = "从前有个小机器人被摆在展台上天天看人来人往，它最羡慕的就是"
    assert opening(long).endswith("，") and len(opening(long)) < len(long)


def test_the_prompt_is_a_portrait_then_the_moment_then_how_to_answer():
    for profile in load_personas(CONFIG).values():
        who = portrait(None, profile["brain"])
        assert who.startswith("你叫小安妮") and profile["brain"] in who
        text = instructions(who, "\n【眼前】张三。")
        assert text.index("你叫") < text.index("【眼前】") < text.index("【先想后说】")
        assert len(who) < 520  # a portrait, not the rulebook it replaced
    assert portrait("小白", "爱笑。").startswith("你叫小白")
    crowded = instructions("我。", "", crowded=True)
    assert "只写【旁人】" in crowded and "旁人" not in instructions("我。", "")


def test_history_is_shown_in_the_shape_asked_for():
    thought = read_thought("得意：夸我呢")
    assert remembered(thought, "一般般吧。") == "【得意：夸我呢】一般般吧。"
    assert remembered(thought, "一般般吧。", crowded=True) == "【对我，得意：夸我呢】一般般吧。"
    assert remembered(None, "从前有只猫", cut=True).endswith("从前有只猫——（话没说完就被打断了）")
    assert tool_note("look_up", '{"query":"猫"}', '{"status":"found"}').startswith("【你刚查资料")
    assert "新来的人" in NEW_COMPANY


def test_chat_settings_become_one_line():
    assert ask_and_length_hint({}) == ""
    asked = {"question_pressure": {"value": "none", "source": "user_setting"}}
    assert "别追问" in ask_and_length_hint(asked)
    assert ask_and_length_hint({"question_pressure": {"value": "none", "source": "observed"}}) == ""


def test_her_voice_carries_the_mood_unless_the_user_asked_for_a_tone():
    plain = SpeechStyle(instruction="声音明亮。", rate=1.06, pitch=1.03, source="runtime_context")
    hurt = with_mood(plain, "委屈")
    assert "委屈" in hurt.instruction and hurt.instruction.startswith("声音明亮。")
    assert hurt.rate < plain.rate and hurt.pitch < plain.pitch and hurt.emotion == "sad"
    assert with_mood(plain, "平静") is plain and with_mood(None, "开心") is None
    asked = SpeechStyle(emotion="serious", source="explicit_user")
    assert with_mood(asked, "开心") is asked
