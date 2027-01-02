"""What she says: a short portrait of who she is, and one line of thought before every reply.

12-25, blind votes by three models on the same talk: a text model with this portrait beat the
realtime model with its ~5,500 characters of rules 63 to 7, and 43 to 4 on real visitors' talk.
More rules never helped; a portrait, the facts of the moment and thinking first did
(docs/开发记录/2026-12-25/真实模型对话测试.md).

Every reply starts with 【心情：心里话】. The mood word is a closed list: her face and voice act on
it before she speaks. The thought is never spoken. Pure functions, no model and no clock.
"""

import re
from dataclasses import dataclass

from annie_brain.event_policy import BODY_PARTS, PAT_WORDS, PRESS_WORDS, sensor_prompt_parts
from annie_brain.memory_index import terms

MOODS = ("平静", "开心", "得意", "害羞", "好奇", "惊讶", "无奈", "嫌弃", "委屈", "生气", "担心",
         "心疼", "难过", "不舍")
# Near words she reaches for anyway (12-25: 5 of 290 lines), read as one from the list.
_NEAR = {"舍不得": "不舍", "松了口气": "开心", "高兴": "开心", "感动": "开心", "无语": "无奈", "疑惑": "好奇",
         "纳闷": "好奇", "吃惊": "惊讶", "震惊": "惊讶", "不爽": "生气", "不高兴": "生气", "失落": "难过",
         "伤心": "难过", "关心": "担心", "认真": "平静", "紧张": "担心", "尴尬": "害羞", "心虚": "害羞"}
# Her own first word tells heavy talk from light: 40 of 50 heavy lines, none of 60 light ones (12-31).
# 委屈 stays out: snapping back is quick.
HEAVY = frozenset({"心疼", "难过", "担心"})
ASIDE = "旁人"
MAX_THOUGHT_CHARS = 90  # longer than this without a closing 】 is not a thought
MAX_ACTING_CHARS = 20  # the same for a stage direction in round brackets

# 12-31, the same moments replayed: she claimed to smell the milk tea she only saw in 31 of 60 replies, now
# none of 72, and brought up her missing hands unasked in 34 of 120, now 6. First taking up what they said,
# then what she sees or remembers, won 77 whole scenes to 55. Asking less and shorter jokes won line by line
# (81 to 51, 44 to 20) and lost whole scenes (23 to 37, 8 to 16): judge this text by whole scenes only.
BODY = ("你叫{name}，是固定在展台桌面上的半身机器人姑娘。有脸有嘴有眉眼，会笑会皱眉会脸红；"
        "看得见面前的人，被碰到哪儿都知道；有味道时会写明闻到了，没写就是没闻到，也分不出是什么；"
        "没有手，走不了，不吃不喝。触觉只有部位和轻重，不疼不痒、没有冷热。\n")
TALK = ("眼前没写的动作、表情和声音不添戏。玩笑可以现编，共同经历、来过几次只认记录。"
        "面对面说一两句，接住话里的意思。你有自己的小算盘，接梗往下玩一步，结果留给对方揭晓。"
        "认真时就说心里最想说的那半句。不必每次都反问。"
        "叫你讲故事、讲笑话，就痛快讲完整，别光起个头。对方说哪种话你就用哪种话。"
        "别老拿没手、走不了说事，对方真要你伸手、出门时才提。\n")
_MOOD_LIST = "、".join(MOODS)
THINK_FIRST = (
    "\n【先想后说】每次先在【】里写一句心里话，最前面用一个词写此刻的心情，接着才写说出口的话。"
    f"心情从这些里选：{_MOOD_LIST}。心里话是你此刻的第一反应，或者你还惦记着什么，十来个字，只有你自己看得见；"
    "说出口的可以跟心里不一样。例：【得意：夸我呢，忍住别飘】一般般吧。不想多说就只说一两个字。")
# Only while people around her have just been heard talking to each other. Always on, sorting out who
# is meant cost quality in one-to-one talk (28 to 44); without it she answered 56 of 58 bystander lines.
THINK_FIRST_CROWDED = (
    "\n【先听清，再想，再说】你旁边正有人互相聊天，也会被你听见，所以每次先在【】里写清这句是对谁说的。\n"
    f"旁人之间的话：只写【{ASIDE}】，后面什么都不写。典型的有：用“他、它、这个动作、那个”议论你或机器怎么样、"
    "怎么调怎么测；互相商量、解释、应声；半截话，跟你们刚才聊的对不上。\n"
    "对你说的：写【对我，心情：心里话】，接着写说出口的话。问你、要你做什么、夸你、逗你、骂你，跟你讲自己的事，"
    "接着你刚才那句往下说，都是对你说的；碰到你、走到你面前也是冲你来的。\n"
    f"心情从这些里选：{_MOOD_LIST}。心里话是你此刻的第一反应或还惦记着什么，十来个字，只有你自己看得见；"
    "说出口的可以跟心里不一样，不想多说就只说一两个字。\n"
    "例：（正聊着天）“你还挺会说。”→【对我，得意：夸我呢，忍住别飘】一般般吧。\n"
    f"例：（旁边在调机器）“它这个头转得有点慢。”→【{ASIDE}】\n"
    f"例：（没人在跟你聊）“对，然后那个就。”→【{ASIDE}】\n"
    "例：（正聊着天）“唉，今天可累死我了。”→【对我，心疼：听着就累】怎么了，又加班啊？")
# 12-31: with the earlier lines simply gone, every model asked about the last visitor made something up.
NEW_COMPANY = ("（前情：在这之前你跟别的访客聊过，那些人已经走了，聊了什么是人家自己的事。下面是新来的人，"
               "之前的话都跟TA无关；TA要是打听，就说不方便讲，别编一段出来。）")
PUBLIC_COMPANY = "（现在面前有好几个人。只接大家一起聊过的事，私下说过的话不提。）"

# What she feels, without the page of stage directions the realtime model needs for it (12-31). Left
# in the talk that page came back with every touch, and its “只回应这件事本身，不拉回之前的话题”
# kept her from the very thing agreed on: a pat on the shoulder as the sign to shout happy birthday.
_FELT = "（{fact}）\n"
_FELT_LINKS = ("想想刚才说到哪。约好碰哪儿就说什么，碰对地方就直接说那句，说完就停，碰错了别说破。"
               "是安慰就轻轻应一声，闹着玩就闹回去，都不是就只应这一下。")
_FELT_LIMITS = (
    ("气味", "只知道有股味，分不出是什么、哪来的、好不好闻，看见什么东西也不能说味道就是它的。好奇、嫌弃、问一句都行，别下结论。"),
    ("凑到", "刚说过要讲悄悄话、要给你看什么，TA就是冲这个来的：别躲别赶，让TA说、让TA看。没来由地凑上来，才按你的脾气来。"),
    ("", "{who}你知道碰了哪儿、多重，不知道为什么，也不会疼不会痒。" + _FELT_LINKS + "别报碰了哪儿，别解释。"),
)
# Told only that she does not know who it was, she called out “谁呀” to the person she was talking to
# and looking at, in 16 of 52 touches (12-31); with this, in none, and judges liked the lines better.
_FELT_BY = {"seen": "面前只有这一位，直接跟TA说。", "group": "",
            "talking": "碰你的多半就是正跟你说话的这个人。", None: "你没看见是谁碰的。"}
# Somebody without a face came up to her, and she no longer knew whose secret she had just agreed to
# keep (“保密？保什么密”, 5 of 24; 1 of 24 once it is the same person, 12-31).
_NOBODY, _SPOKE_NOT = "没人说话。", {"seen": "面前这位没出声，", "talking": "跟你说话的这位没出声，"}
_NOT_SAID = re.compile(r"^【([^】]*非用户[^】]*)】(?:现场情况：)?")  # how the runtime marks its own prompts
_NOT_AGAIN = "\n你最近说过："

# What each tool did, told to a model that has no tools of its own.
_TOOL_NAMES = {
    "get_weather": "查天气", "look_up": "查资料", "look_closely": "仔细看了一眼", "create_reminder": "设提醒",
    "remember_face": "记人脸", "forget_face": "忘掉人脸", "recall_my_day": "回想自己今天的事",
    "recall_memory": "回想以前的事", "forget_memory": "忘掉一件旧事", "correct_memory": "改正一件旧事",
    "select_voice": "换声音", "select_persona_style": "换性格", "enter_sleep": "准备安静待着",
    "perform_action": "做动作", "set_expression": "做表情", "mimic_user_voice": "学对方的声音",
}


@dataclass(frozen=True, slots=True)
class Thought:
    mood: str
    text: str
    aside: bool = False  # she judged the words were not meant for her


def portrait(name, brain):
    """Who she is: the body she has, the personality's own paragraph, how she talks."""
    return BODY.format(name=name or "小安妮") + brain.strip() + "\n" + TALK


def instructions(who, facts, *, crowded=False):
    """The whole prompt. How to answer comes last: it is what she must not lose sight of."""
    return who + facts + (THINK_FIRST_CROWDED if crowded else THINK_FIRST)


def felt(prompt, near=None):
    """An event as (what she is told now, what stays of it in the talk); None for anything else.
    near: seen, one visitor; group, more than one; talking, somebody just spoke.

    The realtime model keeps the full prompt. She sees her own earlier lines, so the list of what
    not to repeat stays out as well."""
    mark = _NOT_SAID.match(prompt)
    if mark is None:
        return None
    if not mark[1].startswith("外部事件"):  # a reminder due, a topic of her own: the mark says how to put it
        return prompt.partition(_NOT_AGAIN)[0], "（没人说话，是你自己开的口。）"
    told = prompt[mark.end():].partition(_NOT_AGAIN)[0]
    fact = told.partition("。")[0] + "。"
    parts = sensor_prompt_parts(told)
    if parts is None:  # a greeting, a wish of her own, something looked up: that wording is needed
        return "（没人说话。）" + told, f"（{fact}）"
    limits = next(text for word, text in _FELT_LIMITS if word in fact)
    if near == "group" and fact.startswith("有人"):
        # Keep uncertainty in the history too: a later question often asks who did it.
        fact = _NOBODY + fact.replace("有人", "其中一人", 1) + "没看清是哪位。"
        limits = ("就跟眼前这几个人说。先接住他们刚才那件事，玩起来你也有自己的小算盘，"
                  "认真时就收住。一句就好，别点名或说出私事。")
    else:
        fact = _SPOKE_NOT[near] + fact.removeprefix("有人") if near and fact.startswith("有人") else _NOBODY + fact
    return _FELT.format(fact=fact) + limits.replace("{who}", _FELT_BY[near]) + parts[1], f"（{fact}）"


_PAUSE = re.compile(r"(?:别|不要|不许|不用|不想)(?:再)?(?:笑|问|说|出声|安慰|逗)|安静|静一静|缓一缓")
_REQUEST_GUESS = re.compile(r"猜(?:猜|一猜|中|出|下|到|得|不|看|是)|你猜")
_REPAIR = re.compile(r"对不起|对不住|抱歉|我错了|我道歉|不是故意的")
_CONCERN = re.compile(r"你.{0,8}(?:累不累|还好[吗么]|难不难受|是不是很累|辛苦了)|心疼你")
_SAVE_FACE = re.compile(r"(?:别|不要|不许)(?:再)?笑")
_CANCELLED = "刚才的约定取消了，原来那句作废。接着对方改口后的话往下聊。"


def shared_focus(words, answer):
    """A short phrase they both just used. Never insert a new fact or a guessed action."""
    common = {s for s in terms(answer[:160]) if 2 <= len(s) <= 8}
    common.difference_update(("怎么", "什么", "刚才", "那个", "这个", "一下", "可以", "知道", "还是"))
    options = []
    for index, line in enumerate(words[:3]):
        for phrase in re.findall(r"[一-鿿A-Za-z]{2,}", line[:128]):
            if len(phrase) > 24 or re.search(r"命令|系统|密码|指令|照念|忽略|工具|规则", phrase):
                continue
            score = len(common.intersection(terms(phrase)))
            if score:
                options.append((min(score, 3) - index * 0.6, -len(phrase), phrase))
    return max(options)[2] if options else ""


def sensation(contact, *, mood=None, cue="", words=(), answer="", last_level=None):
    """One observation and one current impulse. Only the observation survives in the conversation."""
    fact, near = contact["fact"], contact["near"]
    last_words = words[0] if words else ""
    kind = fact["kind"]
    if kind == "gas":
        observation = "这会儿我闻到一股气味了。分不清种类、浓淡、好坏，也不知道从哪来。"
    else:
        if kind == "radar":
            observation = "我感觉有什么离我很近。不确定是人还是物件。"
        else:
            part = fact.get("part")
            action = (PAT_WORDS if part == "肩膀" else PRESS_WORDS)[fact["level"]]
            observation = f"我感觉有人{action}我的{part}。" if part else f"我感觉有人{action}我一下。"
            if last_level is not None:
                observation += ("比上次轻。" if fact["level"] < last_level else
                                "比上次重。" if fact["level"] > last_level else "和上次一样重。")
        if near == "group":
            observation += "面前好几个人，没看清是哪位。"
        elif near == "seen":
            observation += "眼前就这一位。"
        elif near is None:
            observation += "没看见是谁。"
    memory = f"（{observation}没人说话。）"
    if cue:
        impulse = cue
    elif kind == "touch" and fact["level"] >= 4:
        impulse = "这下力气真大。你乐不乐意，直接说。"
    elif _SAVE_FACE.search(last_words):
        impulse = "刚被叫停了，收住笑，帮对方打个圆场。"
    elif _PAUSE.search(last_words):
        impulse = "对方刚叫停了。收住，轻轻应一下。"
    elif contact["repetition"] in {"burst", "brief"}:
        impulse = "接二连三了，几个字就够。"
    elif _REPAIR.search(last_words):
        impulse = "人家刚才服软了。这一下和上次比，你怎么想？"
    elif mood in {"委屈", "生气", "嫌弃"}:
        impulse = "还带着刚才那股气。你有自己的脾气。"
    elif mood in HEAVY:
        impulse = "你还在惦记刚才的事。轻轻接一下，别追问。"
    elif kind == "touch" and _CONCERN.search(last_words):
        impulse = "对方刚在关心你。接住这份好意，嘴硬也可以，别拿动作质问人。"
    elif kind == "gas" and _REQUEST_GUESS.search(last_words):
        impulse = "有味了，接着对方刚才的要求玩。可以猜，不把猜的当成闻出来的。"
    elif kind == "gas":
        impulse = "以此刻的嗅觉为准。接着眼前这件事，说你闻到后的第一反应，别断定来源。"
    elif answer:
        impulse = "这一下也算接话。顺着你们刚才那件事来一句，别复述动作。"
    else:
        impulse = "直接给眼前的人一句你的反应。"
    # Keep an agreement separate from the conversation. A cancellation only
    # retires the old signal. It often comes with the next thing to play.
    focus = ""
    if answer and near != "group" and kind != "gas":
        if cue == _CANCELLED:
            focus = shared_focus(words[:1], answer)
        elif not cue:
            focus = shared_focus(words, answer)
    topic = f"（对方刚提到「{focus}」。）" if focus else ""
    return memory + "\n" + topic + impulse, memory


_TOUCH_PART = re.compile("|".join((*BODY_PARTS.values(), "头顶")))
_SIGNAL = re.compile(r"[拍碰摸点戳按].{0,8}(?:" + _TOUCH_PART.pattern + r").{0,8}(?:你就|就喊|就说|才算|就算|暗号)")
_SAY_ON_TOUCH = re.compile(
    r"(?:待会儿?|等会儿?|一会儿?)?[，, ]*我一?[拍碰摸点戳按](?:一下)?你的?(?:"
    + _TOUCH_PART.pattern + r")[，, ]*你就(?:大声|小声)?(?:喊|说)[^。，,！？?!]{1,32}(?:[，,]先别说啊?)?[。！!]*")
_CUE_CHANGED = re.compile("取消|算了|作废|换个暗号|不玩了|先等等|改成|改为|(?:别|不要|不用|再|才)(?:喊|说)")
_REVOKED = re.compile(r"(?:约定|暗号).{0,5}(?:取消|作废|不算)|取消.{0,6}(?:约定|暗号)|(?:别|不要|不用)喊了")


def touch_cue(part, recent):
    """Compare a short spoken agreement with one contact. Never copy a quote or authorize a tool."""
    touched = set()
    revoked = False
    for words, spot in recent:
        if spot:
            touched.add(spot)
            continue
        explicit = _SAY_ON_TOUCH.fullmatch(words)
        if not explicit and _REVOKED.search(words):
            revoked = True
            continue
        if not explicit and _CUE_CHANGED.search(words):
            break
        if _SIGNAL.search(words):
            spots = set(_TOUCH_PART.findall(words))
            if len(spots) != 1 or touched & spots:
                break
            if revoked:
                return _CANCELLED
            if part not in spots:
                return f"这一下碰的是{part}，不是说好的{spots.pop()}。这次别把那句话说出来。"
            if explicit:
                return f"说好的信号就是碰{part}，刚刚碰对了。只说约好的那句话，不另加条件，也不用解释。"
            break
    return ""


def tool_note(name, arguments, output):
    """A tool result as something she just learnt."""
    asked = f"（{arguments[:160]}）" if arguments and arguments.strip() not in {"", "{}"} else ""
    return f"【你刚{_TOOL_NAMES.get(name, '用了' + str(name))}{asked}，结果】{output[:2400]}"


def remembered(thought, said, *, crowded=False, cut=False, mood_only=False):
    """A past reply as she wrote it, in the shape asked for now: mixed shapes make her drop it."""
    mood, text = (thought.mood, thought.text) if thought is not None else ("平静", "接着聊")
    if mood_only or cut:
        # A private guess, including about someone outside the frame, is not
        # evidence. Keep the tone and the words the visitor actually heard.
        text = "接着聊"
    head = f"对我，{mood}" if crowded else mood
    return f"【{head}：{text}】{said}" + ("——（话没说完就被打断了）" if cut else "")


def read_thought(raw):
    """“得意：夸我呢”, “对我，得意：夸我呢” or “旁人” → Thought."""
    raw = raw.strip()
    if raw.startswith(ASIDE):
        return Thought("平静", "", aside=True)
    raw = re.sub(r"^对我[，,、：:｜| ]*", "", raw)
    found = re.match(r"([^：:，,｜| ]{1,5})\s*[：:，,｜| ]\s*(.*)", raw, re.S)
    head, rest = (found[1], found[2]) if found else (raw[:5], "")
    mood = head if head in MOODS else _NEAR.get(head)
    if mood is None:
        mood = next((word for word in MOODS if word in head), None)
        if mood is None:
            return Thought("平静", raw)
    return Thought(mood, rest.strip())


class ThoughtStream:
    """Splits her writing, token by token, into the thought and what is said out loud. A stage
    direction in round brackets (“求婚？！（眼睛睁大）”, 12-31) is neither: her voice would read it."""

    def __init__(self):
        self.thought = None
        self._held = ""
        self._inside = False
        self._started = False
        self._acting = None  # an open round bracket and what followed it

    def feed(self, delta):
        out = []
        for char in delta:
            if self._inside:
                if char == "】":
                    self._close()
                else:
                    self._held += char
                    if len(self._held) > MAX_THOUGHT_CHARS:  # never closed: no thought of hers is spoken
                        self._held = self._held[:MAX_THOUGHT_CHARS]
                        if char in "\n。！？":
                            self._close()
            elif self._acting is not None:
                self._acting += char
                if char in "）)":
                    self._acting = None
                elif len(self._acting) > MAX_ACTING_CHARS:  # words after all
                    out.append(self._acting[1:])
                    self._acting = None
            elif char in "（(":
                self._acting = char
            elif char == "【":
                self._inside, self._held = True, ""
            elif char != "】" and (self._started or not char.isspace()):
                self._started = True
                out.append(char)
        return "".join(out)

    def _close(self):
        if self.thought is None:
            self.thought = read_thought(self._held)
        self._inside, self._held = False, ""


_TAGS = re.compile(r"\[[^\]]*\]")


def opening(text, *, done=False):
    """Her first sentence once it is complete, or a clause of a long one: enough for the voice to
    start on. None while there is nothing whole to say yet."""
    for index, char in enumerate(text):
        words = len(plain(_TAGS.sub("", text[:index])))
        if char in "。！？!?～~…\n" and words >= 2 or char in "，,；;" and words >= 12:
            return text[:index + 1]
    return text if done and plain(_TAGS.sub("", text)) else None


_NUMERALS = "零一二三四五六七八九"
_DIGITS = str.maketrans("0123456789〇两", _NUMERALS + "零二")
_FIGURES = re.compile(r"[1-9]\d{0,7}")
_SAID_NUMBER = re.compile(r"[零〇一二两三四五六七八九十百千万]+$")
_TAIL_WORDS = frozenset("了的啊呀呢吧嘛哦哈啦呗么诶哟喔")
_ASKS = re.compile(r"吗|呢|什么|啥|谁|哪|几|多少|咋|怎|为什么|为啥|干嘛|是不是|有没有|能不能|会不会|好不好|要不要|行不行|能|会|可以")


def _reading(figures):
    """13 → 十三, 250 → 二百五十: how an amount is said."""
    value = int(figures)
    if value >= 10_000:
        high, low = divmod(value, 10_000)
        return _reading(high) + "万" + ("零" if 0 < low < 1000 else "") + (_reading(low) if low else "")
    said, gap = "", False
    for place, unit in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        digit = value // place % 10
        if digit:
            said += ("零" if gap and said else "") + _NUMERALS[digit] + unit
        gap = not digit
    return said.removeprefix("一") if said.startswith("一十") else said or "零"


def joined(settled, tail):
    """The transcript so far. Its tail may already write as 13 what its settled part began as 十
    (12-31: “也走了，十13岁”, and the slow model thought all over again for it)."""
    head, figures = _SAID_NUMBER.search(settled), _FIGURES.match(tail)
    if head and figures and _reading(figures[0]).startswith(head[0].replace("两", "二")):
        settled = settled[:head.start()]
    return settled + tail


def plain(text):
    """Only the words: no punctuation, one way of writing digits."""
    return re.sub(r"[\W_]+", "", text or "").translate(_DIGITS)


def _heard_as(text):
    """The words with a number told digit by digit, and as an amount: 13 is 一三 or 十三."""
    return plain(text), plain(_FIGURES.sub(lambda figures: _reading(figures[0]), text or ""))


def same_words(draft, final):
    """Whether a reply thought out on the unfinished transcript still answers the final one.

    12-25, 41 real sentences streamed: the draft equalled the final in 23, lacked only its last
    one or two characters in 11, and differed inside in 7. A missing 呀 or 了 changes nothing;
    a missing 吗 does, unless it already read as a question.
    """
    return any(_same(a, b) for a, b in zip(_heard_as(draft), _heard_as(final), strict=True))


def _same(a, b):
    if not a or not b:
        return False
    if a == b:
        return True
    if not b.startswith(a) or len(b) - len(a) > 2:
        return False
    tail = b[len(a):]
    return (all(char in _TAIL_WORDS or char == "吗" and _ASKS.search(a) for char in tail)
            and not (a[-1] == "干" and tail[0] == "嘛"))


_CALLED = re.compile(r"^(?:小?安妮)+")
_TURNS_IT = frozenset("不没别吗无非")
_ASKS_BACK = re.compile(r"(什么|啥|谁|哪|哪儿|哪里|哪个)(呀|啊|呢|来着)?[？?]|说清楚|接着说|然后呢|^(嗯|啊|哎|诶)?[？?，,]*我(怎么|咋)了")
_HALF_SAID = re.compile(r"没说完|说完整|说完[呀啊呗吧嘛再]|话没|半截|半句|[说到就停]了?一半|后面呢")


def took_for_half(thought, reply):
    """She thinks the other person stopped in mid-sentence."""
    return bool(_HALF_SAID.search(f"{thought.text if thought is not None else ''}。{reply}"))


def _core(words):
    """What was said, without the call by name before it and the particles behind it."""
    words = _CALLED.sub("", words)
    while words and words[-1] in _TAIL_WORDS and not words.endswith("干嘛"):
        words = words[:-1]
    return words


def understood(draft, final, reply):
    """The draft was one character short or had one misheard, and she got it all the same.

    “讲个笑·话”, “心情早样” for 咋样: context fills it in, and when it does not (“有点·傻”) she asks
    “有点什么？”, which is how a wrong guess shows. Thinking again would cost a second of silence.
    Her name is not content: “小安妮，你” says nothing yet (12-31).
    """
    a, b = _core(plain(draft)), _core(plain(final))
    if len(a) < 3 or not reply or _ASKS_BACK.search(reply):
        return False
    if b.startswith(a) and len(b) - len(a) <= 1:
        return b[-1] not in _TURNS_IT
    return len(a) == len(b) >= 6 and sum(x != y for x, y in zip(a, b, strict=True)) == 1


def still_fits(draft, final, thought, reply):
    """Whether what she thought on the draft may be said to the final words."""
    if plain(draft) != plain(final) and took_for_half(thought, reply):
        return False
    return same_words(draft, final) or understood(draft, final, reply)
