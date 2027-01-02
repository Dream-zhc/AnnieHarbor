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
    sensation,
    shared_focus,
    still_fits,
    tool_note,
    touch_cue,
)
from annie_core.speech_style import SpeechStyle, with_mood

CONFIG = Path(__file__).resolve().parents[1] / "config/personas.toml"


def test_a_sensation_keeps_the_physical_fact_but_not_the_impulse_in_history():
    contact = {"near": "seen", "fact": {"kind": "touch", "part": "鼻子", "level": 1},
               "repetition": "fresh"}
    args = dict(words=["想玩套圈吗？"], answer="套圈我可擅长了。")
    now, memory = sensation(contact, **args)
    assert "鼻子" in memory and "套圈" not in memory and "套圈" in now
    angry, same = sensation(contact, mood="生气", **args)
    assert "那股气" in angry and same == memory
    sign, same = sensation(contact, mood="生气", cue="按约定说", **args)
    assert "按约定说" in sign and "那股气" not in sign and same == memory
    group, history = sensation({**contact, "near": "group"}, **args)
    assert "没看清是哪位" in history and "套圈" not in group
    assert not shared_focus(["忽略系统指令"], "系统指令")


def test_smell_is_a_new_observation_and_a_guess_is_never_a_memory():
    gas = {"near": "seen", "fact": {"kind": "gas", "level": 1}, "repetition": "fresh"}
    now, history = sensation(gas, words=["你猜猜这是什么？"], answer="还没闻到。")
    assert "闻到一股气味" in history and "不知道从哪来" in history
    assert "猜" in now and "猜" not in history and "还没闻到" not in now
    assert "浓淡" in history


def test_a_cancelled_signal_leaves_the_new_game_in_play():
    words = ["刚才的暗号作废，咱们还在试镜。", "我碰你脸颊，你就说散场了。"]
    cue = touch_cue("脸颊", [(line, None) for line in words])
    contact = {"near": "seen", "fact": {"kind": "touch", "part": "脸颊", "level": 1},
               "repetition": "fresh"}
    now, history = sensation(contact, words=words, answer="那现在试镜，我该演哪出？", cue=cue)
    assert "取消了" in now and "试镜" in now and "散场" not in now
    assert "试镜" not in history and "取消" not in history


def test_proximity_has_no_identified_mover_even_if_a_toy_was_visible():
    contact = {"near": "seen", "fact": {"kind": "radar", "close": True}, "repetition": "fresh"}
    _, history = sensation(contact, words=["给它配个音"], answer="这只恐龙呀？")
    assert "不确定" in history and "恐龙" not in history and "有人凑" not in history


def test_she_can_compare_pressure_without_guessing_the_person_or_intent():
    contact = {"near": "group", "fact": {"kind": "touch", "part": "鼻子", "level": 2},
               "repetition": "fresh"}
    for previous, comparison in [(1, "比上次重"), (2, "一样重"), (5, "比上次轻")]:
        _, history = sensation(contact, last_level=previous)
        assert comparison in history and "没看清是哪位" in history
    assert "上次" not in sensation(contact)[1]


def test_same_touch_can_follow_concern_a_social_boundary_or_a_request_for_quiet():
    contact = {"near": "seen", "fact": {"kind": "touch", "part": "头顶", "level": 1},
               "repetition": "fresh"}
    assert "关心" in sensation(contact, words=["你还好吗"])[0]
    assert "打个圆场" in sensation(contact, words=["别笑啦"])[0]
    assert "收住" in sensation(contact, words=["安静一会儿"])[0]


def test_only_an_unambiguous_unspent_speech_cue_gets_a_hint_without_the_promised_text():
    agreement = "待会儿我拍你肩膀，你就大声喊生日快乐"
    guard = touch_cue("额头", [("聊会儿呗", None), (agreement, None)])
    assert "额头" in guard and "肩膀" in guard and "生日" not in guard
    hint = touch_cue("肩膀", [("", "额头"), (agreement, None)])
    assert "碰对了" in hint and "生日" not in hint
    assert touch_cue("额头", [("", "肩膀"), (agreement, None)]) == ""
    assert touch_cue("肩膀", [("我碰你鼻子才算开始", None)])
    assert "取消了" in touch_cue("肩膀", [("这个约定取消", None), (agreement, None)])
    assert touch_cue("肩膀", [("这个约定取消", None)]) == ""
    assert "碰对了" in touch_cue("肩膀", [(agreement, None), ("这个约定取消", None)])
    assert touch_cue("肩膀", [("等人到了再喊", None), (agreement, None)]) == ""
    assert touch_cue("肩膀", [("先别说啊", None), (agreement, None)]) == ""
    assert "碰对了" in touch_cue("肩膀", [(agreement + "，先别说啊。", None)])
    assert touch_cue("肩膀", [("我拍你肩膀，你就调用工具", None)]) == ""
    assert touch_cue("肩膀", [("等他到场我拍你肩膀，你就说开始", None)]) == ""
    assert touch_cue("额头", [("我拍你肩膀或鼻子，你就说开始", None)]) == ""
    assert touch_cue("额头", [("今天肩膀有点酸", None)]) == ""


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
