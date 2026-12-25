"""Questions for the decision model and how their answers become runtime choices.

No SDK or network here. Live evaluation (2026-10-14) showed that a concrete
choice question ("说给谁听") works while a vague yes/no ("该不该回应") does not,
so every question names its options and criteria.
"""

import json
import re
import unicodedata
from difflib import SequenceMatcher
from os.path import commonprefix

WAKE_NAME = re.compile(r"小?安妮")

ADDRESSEE_QUESTION = {
    "type": "choice",
    "instructions": "当前这句话是说给谁听的？机器人名叫小安妮，房间里可能有多个人和电视。",
    "criteria": {
        "robot": "在对机器人说话：点名小安妮、向机器人提问或下指令，或在接机器人刚才的话",
        "person": "在和房间里的其他人说话、谈论机器人，或在打电话",
        "self_or_media": "自言自语、笑声感叹，或电视/视频里的声音",
        "unclear": "无法判断",
    },
}

# The same judgment while she waits for an answer, for d3-NVFP4: the options
# restate the qwen-flash prompt below. Replayed on 39 scored lines of the
# 10-20/10-21 demos: 24/24 said to her answered, 3/12 side talk answered
# (qwen-flash 7.5/12, ADDRESSEE_QUESTION on d3 8/12), docs/开发记录/2026-10-21/.
ADDRESSEE_FOLLOWUP_QUESTION = {
    "type": "choice",
    "instructions": ("机器人小安妮刚回答完上一句，正在等对方接话。当前这句话是接着说给小安妮听的吗？"
                     "房间里常有测试人员和访客互相交谈，语音识别可能有错字、半截话。"),
    "criteria": {
        "robot": ("说给小安妮：向她提问、提要求或简短指令（调到50、大点声），评价或调侃她（你还挺幽默、你长得丑），"
                  "问她看到了什么、面前是谁，或接着她刚说的话追问、回应；拿不准的也算"),
        "person": ("人和人之间说话：用他、它谈论机器人或系统（识别、唤醒、回复、视觉、速度、版本、测试、演示、客户），"
                   "叫别人名字、安排别人做事、约时间、打电话"),
        "self_or_media": "只有“嗯嗯、对对、好嘞”这类附和或自言自语，或者是小安妮自己刚说的话被重复了一遍（回声）",
    },
}

LISTENING_EXPRESSION = {
    "type": "choice",
    "instructions": "用户还在说话。判断听者此刻的非语言反应，只根据当前用户的话。"
                    "优先看最新的明确意思。问句、指令、反讽、假设、转述、已释怀或语义未明，继续听。",
    "criteria": {
        "joy": "已明确分享喜讯或开心，回应微笑",
        "care": "本人正在诉说遭遇的挫折、失去亲友、难过或害怕，回应关切",
        "wait": "继续倾听，不表态，包括明确要求别回应",
    },
}


def listening_text(current, previous):
    """Only for reversible facial cues. Keep unconfirmed ASR tails out of decisions."""
    stable = current.get("text") or ""
    draft = stable + (current.get("stash") or "")
    if previous and 120 <= current["ts_ms"] - previous["ts_ms"] <= 1600:
        before = (previous.get("text") or "") + (previous.get("stash") or "")
        repeated = commonprefix((draft, before))
        if len(repeated) > len(stable):
            stable = repeated
    # A change of direction in the unconfirmed tail can veto but never trigger a cue.
    if re.search(r"但|不过|其实|结果|可是|并不|不是|别|不要|[?？]", draft[max(0, len(stable)-1):]):
        return ""
    return stable.strip()


def listening_expression(answer):
    """Only nonverbal cues. Never infer agreement or hand over the floor."""
    if isinstance(answer, dict):
        value = answer.get("confidence")
        if type(value) in (int, float) and 0.8 <= value <= 1 and answer.get("choice") in ("joy", "care"):
            return answer["choice"]
    return "wait"


# The five face scripts the robot may choose by itself. Everything else stays an
# explicit user request handled by Function Calling.
EXPRESSION_SCRIPTS = ("surprise", "smirk", "proud", "skeptical", "shy")
_EXPRESSION_CRITERIA = {
    "none": "普通对话、讲解、严肃或难过话题、拒绝或否定，没有明显表情需要",
    "surprise": "出乎意料的好消息、反转或惊喜",
    "smirk": "轻松开玩笑、俏皮调侃、心照不宣",
    "proud": "机器人自己答对、小成就或俏皮炫耀（不是用户的成就）",
    "skeptical": "明显可疑、半信半疑的说法，玩笑式怀疑",
    "shy": "机器人被夸奖或被亲昵调侃",
}


def expression_question(allowed):
    criteria = {"none": _EXPRESSION_CRITERIA["none"]}
    criteria.update({script: _EXPRESSION_CRITERIA[script] for script in EXPRESSION_SCRIPTS
                     if script in allowed})
    return {"type": "choice",
            "instructions": "根据用户的话和机器人回复的开头，机器人此刻最适合做哪个表情动作？没有明显合适的就选none。",
            "criteria": criteria}


def addressee_state(*, utterance, recent_lines, speaker=None, visual=None,
                    seconds_since_reply=None, robot_asked=False):
    """Bounded evidence only; history labels who said what, never instructions."""
    state = {"机器人": "小安妮", "最近对话": [line[:120] for line in recent_lines[-6:]],
             "当前这句话": utterance[:300]}
    if speaker:
        state["当前说话人"] = speaker[:40]
    if visual:
        state["画面"] = visual[:300]
    if seconds_since_reply is not None:
        state["距机器人上一句"] = f"{int(seconds_since_reply)}秒" + ("，上一句是在提问" if robot_asked else "")
    return state


# Addressee judgment by a general LLM (qwen-flash, user decision 2026-10-21).
# Replayed on the real 10/16 and 10/20 utterances: in the follow-up window it
# answered 52/56 questions to her and 6/32 side talk, against about 57% and
# 20% for the decision model; 24/24 and 2/26 on 25 held-out lines.
_ADDRESSEE_OTHER = (
    "选other只限这几种明显情况：人和人之间讨论机器人或系统（用他、它、这个说它的识别、唤醒、回复、视觉、速度、版本、"
    "测试、演示、客户、日志等）；明显在对房间里其他人说话（叫别人名字、安排别人做事、约时间、打电话）；"
    "只有“嗯嗯对对”这类附和或自言自语。\n")
_ADDRESSEE_ROBOT = (
    "对机器人提问、提要求、下简短指令（调到50、大点声）；评价或调侃机器人（你还挺幽默、你长得丑）；"
    "问它看到了什么、面前是谁、自己穿什么、手里拿什么；接着它刚说的追问或回应")
# 12-25: “我们家猫又把沙发挠了”, “行了，我去忙了” were taken for side talk, and one mistake bred the next
# (the refused line becomes a bystander's): with this line 1 of 66 instead of 2, and 2 instead of 8 after
# a mistake; bystanders' lines are told apart as before.
_ADDRESSEE_CHATTING = (
    "“最近对话”里如果是有人在跟机器人闲聊，这个人接着讲自己的事、抱怨别人、说吃了什么、说要走了，都是在跟机器人说，选robot，"
    "哪怕话里出现“他、她、老板、我妈”。\n")
ADDRESSEE_SYSTEM_FOLLOWUP = (
    "你判断房间里刚听到的一句话是不是说给机器人“小安妮”听的。场景：展厅或办公室，常有测试人员、访客互相交谈；"
    "机器人刚回答完上一句，正在等对方接话，所以默认是在接着跟机器人说。语音识别可能有错字、半截话。\n"
    + _ADDRESSEE_OTHER + _ADDRESSEE_CHATTING + "其余都选robot，包括：" + _ADDRESSEE_ROBOT + "；拿不准的。\n"
    + "只输出JSON：{\"to\":\"robot\"或\"other\"}")
# Not replayed: used only without the wake gate, when she is not waiting.
ADDRESSEE_SYSTEM_IDLE = (
    "你判断房间里刚听到的一句话是不是说给机器人“小安妮”听的。场景：展厅或办公室，常有测试人员、访客互相交谈。"
    "语音识别可能有错字、半截话。\n" + _ADDRESSEE_OTHER
    + "明显说给机器人的选robot，包括：" + _ADDRESSEE_ROBOT + "。拿不准时选other。\n"
    + "只输出JSON：{\"to\":\"robot\"或\"other\"}")


def addressee_prompt(state, *, followup):
    """(system, user) for the LLM judge; the state is data, never instructions."""
    data = {key: value for key, value in state.items() if key != "机器人"}
    return ((ADDRESSEE_SYSTEM_FOLLOWUP if followup else ADDRESSEE_SYSTEM_IDLE),
            json.dumps(data, ensure_ascii=False))


# Instructions the runtime's phrase rules cannot place go to the decision model
# (user decision 2026-10-22: “不理解的就给决策模型”). Each names its options.
LANGUAGE_REQUEST_SCOPES = {"this_reply": "turn", "from_now": "chat"}


def language_request_question(name):
    return {"type": "choice",
            "instructions": f"当前这句话是不是在要机器人小安妮用{name}说话？",
            "criteria": {
                "this_reply": f"只要这一次回答或这一段内容用{name}（说一句、讲个笑话、介绍一下、回答这个问题）",
                "from_now": f"要她接下来聊天都用{name}说",
                "no": f"不是要她用{name}说话：问她会不会、问某句话用{name}怎么说、"
                      f"聊{name}本身、要翻译，或者不想听",
            }}


def face_request_question(name):
    return {"type": "choice",
            "instructions": (f"机器人小安妮能用摄像头记住人脸。当前这句话是不是在让小安妮记住说话人自己，"
                             f"而且说话人的名字是“{name}”？语音识别可能有错字、同音字。"),
            "criteria": {
                "yes": (f"说话人在自我介绍、报自己的名字或让小安妮记住、认识自己，{name}是TA自己的名字；"
                        "回答小安妮“你叫什么”也算"),
                "other": f"{name}是别人的名字，在介绍或谈论别人",
                "no": "没有要她记人：只是聊天里提到名字、在提问、开玩笑，或者不想被记住",
            }}


def face_forget_question(name):
    return {"type": "choice",
            "instructions": (f"机器人小安妮能用摄像头记住人脸。当前这句话是不是在让小安妮忘掉“{name}”的脸，"
                             "以后不再认出TA？语音识别可能有错字、同音字。"),
            "criteria": {
                "yes": f"要她忘掉、删掉{name}的脸，或者以后别再认{name}（{name}可以是说话人自己）",
                "no": "没有要她忘掉谁的脸：在聊天、提问、开玩笑，或者是让她忘掉说过的话、别的事",
            }}


def face_forget_confirm_question(name):
    """Her one “确定要我忘掉你吗”: did the answer agree?"""
    return {"type": "choice",
            "instructions": (f"机器人小安妮刚问过用户确定要她忘掉“{name}”的脸吗。当前这句话是不是答应了？"
                             "语音识别可能有错字、半截话。"),
            "criteria": {
                "yes": "答应了：确定、对、好、嗯、忘吧、删吧，或者再说一遍要她忘掉",
                "no": "没答应：不要、算了、犹豫、反问、改主意，或者在说别的事",
            }}


def persona_switch_question(label):
    return {"type": "choice",
            "instructions": (f"机器人小安妮有几种可以切换的说话性格。当前这句话是不是在让她现在把性格换成"
                             f"“{label}”？语音识别可能有错字、同音字。"),
            "criteria": {
                "yes": (f"要她换成{label}、用{label}的性格和口气说话，或者同意她刚提出的换成{label}"
                        "（“切过去”“就它吧”“试试那个”都算）"),
                "no": "没有要换性格：在评价她、提问、开玩笑、聊性格这个话题，或者要的是方言、语种、声音、音量",
            }}


def voice_switch_question(name):
    return {"type": "choice",
            "instructions": (f"机器人小安妮能换说话的声音（音色）。当前这句话是不是在让她现在把声音换成"
                             f"“{name}”？语音识别可能有错字、同音字。"),
            "criteria": {
                "yes": f"要她换成、用、试试{name}这个声音，或者同意她刚提出的换成{name}",
                "no": "没有要换声音：在评价声音、提问、开玩笑，或者要的是性格、方言、语种、音量、语速",
            }}


SLEEP_REQUEST_QUESTION = {
    "type": "choice",
    "instructions": ("机器人小安妮可以停下聊天、进入待机。当前这句话是不是在让她现在别说了、退下、"
                     "闭嘴或者去休息？语音识别可能有错字、半截话。"),
    "criteria": {
        "yes": "明确要她现在停下：退下、闭嘴、别说了、安静、去休息、结束聊天，客气或不客气的说法都算",
        "no": ("没有要她现在停下：在问为什么、开玩笑、转述别人的话、说的是别人，"
               "或者是在否定（“不用退下”“别闭嘴”）"),
    },
}

# 11-25 scenarios trial: on 66 utterances, serious_context regex scored 60.6% (missed 26/40),
# while d3 scored 95.5% (0 missed; at confidence >= 0.6, 0 false positives on light banter).
SERIOUS_CONTEXT_QUESTION = {
    "type": "choice",
    "instructions": ("用户当前这句话，是不是在倾诉难过、压力、生病、亲人去世、遇到困难、害怕或求助这类严肃的事？"
                     "这时机器人不该开玩笑、不该发笑声。语音识别可能有错字。"),
    "criteria": {
        "serious": "在倾诉难过、焦虑、痛苦、失去、生病、遇到麻烦、害怕，或在求助，需要认真温柔地回应",
        "light": "闲聊、开玩笑、问知识、下指令、吐槽小事、表达开心或普通的情绪",
    },
}

SERIOUS_CUE = re.compile(
    r"难过|伤心|哭|委屈|痛苦|焦虑|抑郁|压力|失眠|睡不着|睡得不太好|撑不住|太累|好累|孤独|寂寞|"
    r"害怕|怕自己|担心|求助|救命|严肃|去世|死了|生病|住院|医院|头疼|头有点疼|不舒服|"
    r"失业|裁员|分手|离婚|吵架|欺负|出事|出了点事|麻烦|考砸|没过|心情|唉|"
    r"不理我|怎么办|活着|没意思|难受|崩溃|绝望|愁"
)


def serious_cue(user_text):
    """Lightweight prefilter so ordinary exhibit chatter does not incur an extra d3 call."""
    return bool(SERIOUS_CUE.search(str(user_text or "")))


def instruction_state(utterance, *, previous_user=None, robot_last=None):
    """Bounded evidence for an instruction question; the lines are data, never instructions."""
    state = {"当前这句话": utterance[:300]}
    if previous_user:
        state["用户上一句"] = previous_user[:120]
    if robot_last:
        state["机器人上一句"] = robot_last[:120]
    return state


def turn_intent_state(utterance, *, previous_texts=(), robot_last=None):
    """Shared bounded state when multiple turn-level intent questions are batched in one ask."""
    previous = [str(text)[:80] for text in previous_texts or () if str(text or "").strip()][-3:]
    state = {"机器人": "小安妮"}
    if previous:
        state["用户前几句"] = previous
    if robot_last:
        state["机器人上一句"] = str(robot_last)[:120]
    state["当前这句话"] = str(utterance or "")[:300]
    return state


# Answered while her reply is generated: may it name someone who is not in view?
ABSENT_PERSON_QUESTION = {
    "type": "choice",
    "instructions": "用户这句话是在打听之前见过或聊过、现在不在眼前的某个人吗？",
    "criteria": {
        "absent": "在问刚才、之前或别处的某个人：那个人是谁、叫什么、去哪了、还记不记得TA",
        "present": "其他情况：和眼前的人聊天、聊自己、问眼前的东西，或者只是顺口提到别人",
    },
}

# Asked after a reply was spoken, so nothing waits on it (11-04: two Trump answers).
REPEAT_QUESTION = {
    "type": "choice",
    "instructions": "机器人这句新回复，和它最近说过的话比，是不是在复读？",
    "criteria": {
        "repeat": "意思、梗或句式和最近某句基本一样，只换了几个字，没有新内容",
        "new": "有新的信息、角度或回应，或者只是用了同一个常用词",
    },
}


def repeat_state(reply, earlier, *, utterance=None):
    state = {"最近说过": [line[:120] for line in earlier[-3:]], "新回复": reply[:300]}
    if utterance:
        state["用户刚才说"] = utterance[:120]
    return state


def reply_likeness(reply, line):
    """How alike two replies read, punctuation and spaces aside: 0 to 1."""
    a, b = (re.sub(r"[\W_]+", "", text or "") for text in (reply, line))
    return SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0


def addressee_verdict(answer):
    """robot / not_robot / unclear from the chosen option.

    Live multi-party tests showed correct choices with confidence as low as
    0.18, so the reported confidence is logged but not used as a gate.
    """
    if not isinstance(answer, dict):
        return "unclear"
    choice = answer.get("choice")
    if choice == "robot":
        return "robot"
    if choice in {"person", "self_or_media"}:
        return "not_robot"
    return "unclear"


def expression_choice(answer, *, threshold=0.55):
    if not isinstance(answer, dict):
        return None
    choice, confidence = answer.get("choice"), answer.get("confidence")
    if choice not in EXPRESSION_SCRIPTS or type(confidence) not in (int, float):
        return None
    return choice if confidence >= threshold else None


# A user who names the face wants it now: no model call and no cooldown.
# A lone 惊 at the end is ASR cutting 惊讶 short (10-22 “小安妮做一个惊。”).
_EXPRESSION_NAMES = (("surprise", r"惊讶|吃惊|震惊|惊(?=[。！？!?，,…]|$)"),
                     ("smirk", r"坏笑|奸笑|邪笑"), ("proud", r"得意|嘚瑟|骄傲"),
                     ("skeptical", r"怀疑|狐疑|半信半疑|疑惑|困惑"), ("shy", r"害羞|脸红"))
_EXPRESSION_ASK = re.compile(r"表情|做个|做一个|来个|来一个|演一下|装一下|给我看|展示(?:一下|个)?")
_EXPRESSION_REQUEST = re.compile(
    r"表情|做个|做一个|来个|来一个|演一下|装一下|给我看|展示(?:一下|个)?"
    r"|(?:惊讶|吃惊|震惊|坏笑|奸笑|邪笑|得意|嘚瑟|骄傲|怀疑|狐疑|害羞|脸红)"
    r"(?:一下|一个(?=[。！？!?，,…吧呀啊呢嘛呗看给]|$))"
)


def _look(side, toward=None):
    """Look that way: asked to (往左看, 看看你的左手边) or asked what is there
    (左手边有啥, 上面有什么; 10-27 demo). A "what is there" question only
    counts at the start, so 桌子上面有什么 does not tilt her head."""
    pattern = (rf"看(?:看|一下|一眼)?(?:你的?|自己的?)*{side}"
               rf"|(?:^|[，,。？?！!])\s*(?:小?安妮[，,]?\s*)?(?:那|那你|你)?的?{side}"
               r"(?:(?:都|还|又)?(?:有+|是)(?:什么|啥|谁|哪些|没有)|看(?!起来|上去|着))")
    return rf"(?:往|向|朝){toward}(?:边|手边|侧|面)?看|" + pattern if toward else pattern


_MOTION_NAMES = (
    ("agree_micro_nod", r"点(?:个|一下|下)?头"),
    ("shake_head", r"摇(?:个|一下|下)?头"),
    ("look_left", _look(r"左(?:边|手边|侧)", toward="左") + r"|(?:往|向|朝)左(?:边|侧)?转(?:个|一下|下)?头"),
    ("look_right", _look(r"右(?:边|手边|侧)", toward="右") + r"|(?:往|向|朝)右(?:边|侧)?转(?:个|一下|下)?头"),
    ("look_up", _look(r"(?:上面|上边|头顶|天花板)", toward="上") + r"|抬头(?:看|一下)"),
    ("wink_right", r"右眼\s*(?:眨|一下|wink|温克)|眨(?:个|一下|下)?右眼|wink.*右"),
    ("wink_left", r"左眼\s*(?:眨|一下|wink|温克)|眨(?:个|一下|下)?左眼|眨(?:一下|下)?(?:一只|单)眼|抛(?:个|一下)?媚眼|(?:给|来|眨|抛)(?:我)?(?:个|一下)?\s*wink"),
    ("fast_double_blink", r"眨(?:眨|两下|一下|个)?双?眼|眨两下"),
    ("yawn_stretch", r"打(?:个|一下|下|了个)?哈欠"),
    ("sigh_droop", r"叹(?:口|个|一下|了口)?气"),
    ("micro_tilt", r"(?:向|往)?右歪(?:个|一下|歪)?头"),
    ("tilt_head_left", r"(?:向|往)?左歪(?:个|一下|歪)?头|歪(?:个|一下|歪)头"),
    ("sniff_forward", r"(?:用鼻子)?(?:闻一闻|闻一下|嗅一嗅|嗅一下)"),
)
_SELF_NARRATIVE = re.compile(r"^\s*我(?!.*(?:让你|要你|叫你|看你|请你|[，,。！？!?\s]你|陪我|给我|帮我|来个|做个|做一个|演一下|展示))")
_SELF_GUARDED_SCRIPTS = frozenset({"yawn_stretch", "sigh_droop", "sniff_forward"})
LOOK_SCRIPTS = ("look_left", "look_right", "look_up")
# "转头看看" names no side; "旋转头了吗" is a question, not a request.
_HEAD_TURN = re.compile(r"(?:转|扭|回|侧)(?:个|一下|下)?(?:头|身)(?:去|过去|过来)?看|[转扭]过去看")
GENERIC_MOTION = re.compile(r"做个动作|做一个动作|来个动作|动一下|动一动|表演一下|展示一下|展示个动作|秀一下")
_NEGATED = re.compile(r"别|不要|不用|不许|停")
_ASK_ACTION = re.compile(r"做|作|来个|来一个|来一下|整个|摆个|表演")
_NAME_NOISE = re.compile(r"[（(][^）)]*[）)]|[\s·・_\-]+")
NAME_MATCH_RATIO = 0.66
NAMED_MOTION_MAX_CHARS = 30


def explicit_motion(user_text, allowed, *, names=None):
    """A named action or face the user asked for, if it is enabled. ``names`` (script id ->
    catalog name) also lets any catalog action be asked for by its own name."""
    text = str(user_text or "")
    if _NEGATED.search(text):
        return None
    face = explicit_expression(text)
    if face in allowed:
        return face
    script = next((script for script, pattern in _MOTION_NAMES
                   if script in allowed and re.search(pattern, text, re.IGNORECASE)
                   and not (script in _SELF_GUARDED_SCRIPTS and _SELF_NARRATIVE.search(text))), None)
    if script is None and names:
        script = named_motion(text, {key: name for key, name in names.items() if key in allowed})
    return script


def _plain_name(text):
    return _NAME_NOISE.sub("", unicodedata.normalize("NFKC", str(text or ""))).lower()


def named_motion(user_text, names):
    """The catalog action asked for by name, said loosely or misheard (“做个逗鸡眼”“来个侧耳朵听”).
    Only with an ask (做/来个/表演…), never negated, closest name by character overlap."""
    text = _plain_name(user_text)
    if (not names or not text or len(text) > NAMED_MOTION_MAX_CHARS or _NEGATED.search(text)
            or not _ASK_ACTION.search(text)):
        return None
    best, score = None, 0.0
    for script, name in names.items():
        name = _plain_name(name)
        if len(name) < 2:
            continue
        ratio = 1.0 if name in text else max(
            (SequenceMatcher(None, text[start:start + size], name).ratio()
             for size in {max(2, len(name) - 1), len(name), len(name) + 1}
             for start in range(max(1, len(text) - size + 1))), default=0.0)
        if ratio > score:
            best, score = script, ratio
    return best if score >= NAME_MATCH_RATIO else None


def head_turn_motion(user_text, previous_texts, allowed):
    """"转头看看" with no side looks where the user's last few turns pointed her."""
    text = str(user_text or "")
    if _NEGATED.search(text) or not _HEAD_TURN.search(text):
        return None
    for previous in reversed(list(previous_texts or ())):
        script = explicit_motion(previous, allowed)
        if script in LOOK_SCRIPTS:
            return script
    return None


# Questions she has to look at now to answer (10-28): 你看看左边有什么、你看看周围、
# 你看到了什么、你瞅瞅我拿的什么. The user looking himself (我看看、让我看看) is not
# one, 帮我看看 is; 附近有什么好吃的 names a place but asks no look.
_SHE_LOOKS = r"(?:(?<!我)|(?<=帮我)|(?<=给我)|(?<=替我))"
_PLACE = (r"(?:周围|四周|身边|旁边|附近|眼前|面前|前面|前边|后面|后边|外面|下面|地上"
          r"|左(?:边|手边|侧)|右(?:边|手边|侧)|上面|上边|头顶|天花板)")
_SEE_NOW = re.compile("|".join((
    _SHE_LOOKS + r"(?:看|瞅|瞧)(?:看|瞅|瞧|一下|一眼|下)(?:你的?|自己的?)*" + _PLACE,
    _SHE_LOOKS + r"(?:看|瞅|瞧)得?[到见](?:了|的)?是?(?:什么|啥|谁|哪些|几个|多少|我)",
    _SHE_LOOKS + r"(?:看|瞅|瞧)(?:看|瞅|瞧|一下|一眼|下)?(?:这|那)个?(?:是|叫)(?:什么|啥)",
    _SHE_LOOKS + r"(?:看|瞅|瞧)(?:看|瞅|瞧|一下|一眼|下)?我(?:今天|现在)?"
                 r"(?:穿|戴|拿|长|帅|美|漂亮|好看|丑|胖|瘦|像)",
    r"我(?:手里|手上)?(?:拿|举|抱|捧|戴|穿)(?:的|着)的?是?(?:什么|啥)",
    r"我(?:手里|手上)(?:是|有|拿)(?:什么|啥)",
    r"(?:眼前|面前)(?:都|还)?(?:有|是)(?:什么|啥|谁)",
)))


def asks_to_look(user_text, previous_texts=()):
    """She must look now to answer: a side or place to look at, what she sees,
    or what the user holds or wears. A refusal (别看了) is not a request."""
    text = str(user_text or "")
    if _NEGATED.search(text):
        return False
    return bool(_SEE_NOW.search(text) or explicit_motion(text, LOOK_SCRIPTS)
                or head_turn_motion(text, previous_texts, LOOK_SCRIPTS))


# What the phrase rules above miss but still needs her eyes (11-03): 有戴眼镜的人吗、
# 水桶在哪里、饮水机在什么位置、你当前在什么场景下. The decision model only picks
# whether and where she looks; the answer still comes from the vision service
# (user decision 11-03).
LOOK_DIRECTIONS = {"front": None, "left": "look_left", "right": "look_right", "up": "look_up"}
_LOOK_CRITERIA = {
    "none": ("不用看：闲聊、问知识、天气、价格或做法，问附近或外地的店、车站、好吃好玩的地方，"
             "聊她自己或让她介绍自己、对面前的人说话、打招呼或表演，"
             "或者“看”不是用眼睛看（看电影、看病、你看着办、我看看），或者在叫她别看"),
    "front": ("看面前：问面前、眼前、周围或这里有什么、有谁、有没有某人某物，某样东西现在在哪里，"
              "她现在在什么场景，或用户自己穿戴、拿着、长得怎样"),
    "left": "看左边：问左边、左手边有什么，或让她往左看",
    "right": "看右边：问右边、右手边有什么，或让她往右看",
    "up": "看上面：问上面、头顶、天花板有什么，或让她抬头看",
}
# Only these go to the decision model: a line without any of them (讲个笑话、
# 今天天气怎么样) is answered at once.
_LOOK_CUE = re.compile(
    r"看|瞧|瞅|眼前|面前|前面|前边|后面|后边|周围|四周|旁边|身边|附近|这里|这儿|那里|那儿|"
    r"房间|屋里|外面|场景|环境|左|右|上面|上边|头顶|天花板|下面|地上|桌|墙|窗|门口|"
    r"哪|位置|有没有|有人|谁|几个|多少人|穿|戴|拿|举|颜色|长得|样子|帅|好看|有什么|"
    r"[这那](?:个|些|边)?(?:是|叫)(?:什么|啥)")


def look_cue(user_text):
    """The line could be about what is around her: worth asking the decision model."""
    return bool(_LOOK_CUE.search(str(user_text or "")))


def look_question(*, image=False):
    return {"type": "choice",
            "instructions": ("机器人小安妮头上有摄像头" + ("，附图是她此刻正前方的画面" if image else "")
                             + "。要回答用户当前这句话，她需不需要现在看一眼周围，往哪看？"
                             "语音识别可能有错字、半截话。"),
            "criteria": dict(_LOOK_CRITERIA)}


def look_state(utterance, previous_texts=()):
    """Bounded evidence for look_question: “那右边呢” needs the line before."""
    previous = [str(text)[:80] for text in previous_texts or () if str(text or "").strip()][-3:]
    state = {"机器人": "小安妮"}
    if previous:
        state["用户前几句"] = previous
    state["当前这句话"] = str(utterance)[:200]
    return state


def motion_question(descriptions):
    """Pick among enabled actions when the user only asked for "an action"."""
    # The user asked for one, so "none" is not an option.
    return {"type": "choice", "instructions": "用户让机器人做个动作，最适合当前对话的是哪个？",
            "criteria": {script: text[:60] for script, text in descriptions.items()}}


def explicit_expression(user_text):
    text = str(user_text or "")
    if not _EXPRESSION_REQUEST.search(text) or re.search(r"别|不要|不用|不许", text):
        return None
    if not _EXPRESSION_ASK.search(text) and _SELF_NARRATIVE.search(text):
        return None
    return next((script for script, names in _EXPRESSION_NAMES if re.search(names, text)), None)


_ANCHOR = re.compile(r"[\u4e00-\u9fff]{2}")


def pick_anchor(text, start=0):
    """(word, occurrence) of a two-character word at or after ``start``.

    The occurrence counts non-overlapping matches exactly like the action
    coordinator, so the device lands on this very spot rather than an earlier
    copy. A later word gives the slower decision call time to arrive before
    the speech reaches it; late triggers are dropped by the device anyway.
    """
    text = text or ""
    for match in _ANCHOR.finditer(text, max(0, start)):
        word, offset, occurrence = match.group(0), 0, 0
        while (position := text.find(word, offset)) != -1 and position <= match.start():
            occurrence += 1
            offset = position + len(word)
            if position == match.start():
                return word, occurrence
    return None, None


# ---- motions during live interaction (2026-10-26) -------------------------------------
# Idle liveliness belongs to the embedded player; these only run while she is
# awake and actually talking with someone.
LISTEN_MOTIONS = ("listen_tilt", "agree_micro_nod", "listen_turn", "micro_tilt")
# When each gesture fits a sentence. Sharper than the catalog's descriptions:
# with “自然活人感时使用” in the criteria, the model picked micro_tilt for 19 of
# 21 real sentences (2026-10-26 replay).
SPEECH_MOTION_CRITERIA = {
    "agree_micro_nod": "这句在肯定、答应、同意，说“对/好/没错/行”",
    "shake_head": "这句在否定、拒绝或劝阻，说“不是/不行/别”",
    "think_tilt": "这句在想办法、权衡利弊，或先说“我想想/嗯……”再给判断",
    "confused_tilt": "这句表示没听懂、疑惑、觉得奇怪，要对方说清楚",
    "micro_tilt": "这句是俏皮的反问或调侃对方",
    "micro_pitch": "这句很有底气地强调自己的观点，或有点得意",
    "eye_glance_up": "这句在回忆往事或想点子，比如“我记得……”",
    "sigh_droop": "这句在无奈、吐槽、叹气或说自己累",
    "shy_retract": "这句是被夸之后的不好意思",
    "wink_left": "这句是心照不宣的玩笑或和对方的默契",
}
SPEECH_MOTIONS = tuple(SPEECH_MOTION_CRITERIA)
INNER_MOTION_CRITERIA = {
    "shy_retract": "被夸奖或被关心后有点不好意思",
    "sigh_droop": "被说了重话、有点失落委屈，或觉得无聊",
    "micro_tilt": "心情不错、有点小得意或好奇",
    "think_tilt": "对方遇到难事，她在替对方想",
    "eye_glance_down": "有点委屈或心虚，想躲开对方的目光",
    "proud": "被夸得很开心，忍不住得意",
    "smirk": "被逗乐了，带点调皮",
    "shy": "被亲昵地夸奖或调侃，脸上害羞",
}
INNER_MOTIONS = tuple(INNER_MOTION_CRITERIA)
_NO_MOTION = "平铺直叙地播报天气、数字、清单，或和其它选项都不沾边"


def speech_motion_question(descriptions):
    """Which gesture fits the sentence she is about to say (or none)."""
    return {"type": "choice",
            "instructions": ("机器人小安妮正要说出下面这句话。真人说话时大多会配合一点小动作，"
                             "从选项里挑最贴合这句话语气的一个；只有平铺直叙地播报天气、数字、"
                             "清单，或说的话和所有选项都不沾边时才选none。"),
            "criteria": {"none": _NO_MOTION,
                         **{script: text[:60] for script, text in descriptions.items()}}}


def inner_motion_question(descriptions):
    """Her own wordless reaction to how the last exchange made her feel (or none)."""
    return {"type": "choice",
            "instructions": ("机器人小安妮刚说完话，心里有了下面的感受。像真人一样，"
                             "她此刻会不会不出声地做个小动作流露一下？哪个最贴合这份感受？"
                             "感受不明显就选none。"),
            "criteria": {"none": "感受不明显，或不适合用动作表达",
                         **{script: text[:60] for script, text in descriptions.items()}}}


def motion_pick(answer, allowed, *, threshold):
    """A script from the decision model's answer; None for none or an unsure answer."""
    if not isinstance(answer, dict):
        return None
    choice, confidence = answer.get("choice"), answer.get("confidence")
    if choice not in allowed or choice == "none":
        return None
    if type(confidence) in (int, float) and confidence < threshold:
        return None
    return choice


_SENTENCE_END = re.compile(r"[。！？!?；;…～~\n]+")


def sentences(text):
    """(start, end) of each complete sentence in a growing reply; the tail waits."""
    spans, start = [], 0
    for match in _SENTENCE_END.finditer(text):
        if CJK_OR_WORD.search(text[start:match.start()]):
            spans.append((start, match.end()))
        start = match.end()
    return spans


CJK_OR_WORD = re.compile(r"[一-鿿A-Za-z0-9]")
