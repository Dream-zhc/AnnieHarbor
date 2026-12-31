"""What she says: the portrait, the thought before every line, and what the transcript may lack."""

from pathlib import Path

import pytest
from annie_brain.persona import ask_and_length_hint, load_personas
from annie_brain.saying import (
    MOODS,
    NEW_COMPANY,
    ThoughtStream,
    instructions,
    joined,
    opening,
    portrait,
    read_thought,
    remembered,
    same_words,
    still_fits,
    tool_note,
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


@pytest.mark.parametrize("size", [1, 4, 99])
def test_what_she_would_act_out_is_not_said(size):
    assert split("【惊讶：大事】求婚？！（眼睛睁大）那你去呀。", size)[1] == "求婚？！那你去呀。"
    assert split("【开心：嗯】(笑)行。（歪头", size)[1] == "行。"
    long = "【平静：嗯】票价（周一到周五是六十块钱，周末是八十，学生半价还送一杯水）嘛。"
    assert split(long, size)[1].endswith("学生半价还送一杯水）嘛。")  # that long, it is part of the sentence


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
    ("也走了，十三岁", "也走了，13岁。", True),          # an amount and its figures are the same words
    ("我住一二零八", "我住1208。", True),                # and so are figures read out one by one
    ("两点开会", "2点开会。", True),
    ("也走了，十三岁", "也走了，30岁。", False),
    ("小安妮，在干", "小安妮，在干嘛呢？", False),       # 嘛 is half of 干嘛 here, not a particle
])
def test_which_unfinished_transcripts_she_may_answer(draft, final, same):
    assert same_words(draft, final) is same


@pytest.mark.parametrize("settled, tail, whole", [
    ("也走了，十", "13岁", "也走了，13岁"),               # 12-31: the tail rewrote what was already there
    ("一共二百", "250块", "一共250块"),
    ("我十", "点到的", "我十点到的"),
    ("有十", "2个", "有十2个"),                           # not the beginning of that figure: left alone
    ("", "你好", "你好"),
])
def test_a_number_is_not_in_the_draft_twice(settled, tail, whole):
    assert joined(settled, tail) == whole


@pytest.mark.parametrize("draft, final, thought, reply, got", [
    ("那你给我讲个笑", "那你给我讲个笑话。", "", "行吧，听好了。", True),
    ("你今天心情早样啊", "你今天心情咋样啊？", "", "还行吧。", True),       # one misheard
    ("你今天看着有点", "你今天看着有点傻。", "", "有点什么？", False),       # she did not get it, and says so
    ("你今天看着有点", "你今天看着有点傻。", "", "话别说一半呀。", False),
    ("你吃饭了", "你吃饭了没？", "", "我不吃饭。", False),                   # turned into a question
    ("北京明天冷", "北京明天冷不冷？", "", "冷就多穿点。", False),
    ("那咱俩", "那咱俩和好吧。", "", "咱俩怎么了。", False),                 # two characters: too much
    ("讲个笑", "讲个笑话。", "", "", False),                                 # nothing thought out yet
    ("你听", "你听歌", "", "听着呢。", False),
    # 12-31, real voice: her name was counted as content, and she asked for the rest of a whole sentence.
    ("小安妮，你", "小安妮，你好呀！", "好奇：怎么话说一半就没了", "嗯？我怎么了，你说完呀。", False),
    ("小安妮，在", "小安妮，在干嘛呢？", "开心：来人了", "在呢在呢。", False),
    ("你说我要不要辞", "你说我要不要辞职？", "好奇：话没说完呢", "辞啥？", False),
    ("你等一下我话还没说完", "你等一下我话还没说完！", "无奈：好好好，等你说完", "行，你说。", True),  # word for word
])
def test_what_she_thought_on_the_draft_is_said_only_if_it_fits(draft, final, thought, reply, got):
    assert still_fits(draft, final, read_thought(thought) if thought else None, reply) is got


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
    assert "委屈" in hurt.instruction and hurt.instruction.startswith("这一句收起笑意")
    assert with_mood(plain, "开心").instruction.startswith("声音明亮。")
    assert "四川话" in with_mood(SpeechStyle(instruction="用四川话说。", source="chat_preference"), "心疼").instruction
    assert hurt.rate < plain.rate and hurt.pitch < plain.pitch and hurt.emotion == "sad"
    assert with_mood(plain, "平静") is plain and with_mood(None, "开心") is None
    asked = SpeechStyle(emotion="serious", source="explicit_user")
    assert with_mood(asked, "开心") is asked
