"""Facial emotion perception and expressive output planning (pure brain logic).

Two explicit stages showcase the robot brain:
1. Perception: read the person's facial/body emotion from camera or visual
   observations and phrase what she notices in plain, everyday Chinese.
2. Deliberation: weigh the person's emotion, her own persona/mood, whether
   anyone is currently talking, and her body's real action catalog to choose
   how to respond (observe, action, sound, speech, or a combination) and
   explain that choice in plain Chinese.

No SDK, HTTP, Room, SQLite, or clock dependency here.
"""

import json
import re

EMOTIONS = {
    "happy": {"label": "开心微笑", "short": "开心", "emoji": "😊", "valence": 0.14},
    "surprised": {"label": "惊讶意外", "short": "惊讶", "emoji": "😮", "valence": 0.06},
    "curious": {"label": "好奇期待", "short": "好奇", "emoji": "🤔", "valence": 0.08},
    "focused": {"label": "专注认真", "short": "专注", "emoji": "🧐", "valence": 0.0},
    "tired": {"label": "疲惫困倦", "short": "疲惫", "emoji": "😪", "valence": -0.05},
    "sad": {"label": "低落难过", "short": "低落", "emoji": "😔", "valence": -0.10},
    "annoyed": {"label": "烦躁不满", "short": "烦躁", "emoji": "😤", "valence": -0.08},
    "confused": {"label": "疑惑琢磨", "short": "疑惑", "emoji": "😕", "valence": -0.02},
    "neutral": {"label": "平静自然", "short": "平静", "emoji": "😌", "valence": 0.0},
}

INTENSITIES = {
    "subtle": "细微",
    "moderate": "明显",
    "strong": "强烈",
}

OUTPUT_MODES = {
    "observe": {"label": "静静陪伴", "channels": ()},
    "action": {"label": "动作表情", "channels": ("action",)},
    "sound": {"label": "轻声回应", "channels": ("sound",)},
    "speech": {"label": "言语回应", "channels": ("speech",)},
    "sound_and_action": {"label": "声音 + 动作", "channels": ("sound", "action")},
    "speech_and_action": {"label": "言语 + 动作", "channels": ("speech", "action")},
}

EXPRESSIONS_BY_EMOTION = {
    "happy": "喜",
    "surprised": "乐",
    "curious": "乐",
    "focused": "中",
    "tired": "哀",
    "sad": "哀",
    "annoyed": "中",
    "confused": "中",
    "neutral": "中",
}

# Candidate body/face scripts suited for reacting to a visitor's emotion,
# ordered by preference per emotion; runtime always intersects with the robot's
# own allowed action catalog.
EMOTION_ACTION_PREFS = {
    "happy": ("smile_nod", "smile", "wink_left", "agree_micro_nod", "nod", "smirk", "micro_tilt"),
    "surprised": ("surprise", "fast_double_blink", "micro_pitch", "tilt_head_right"),
    "curious": ("micro_tilt", "tilt_head_right", "tilt_head_left", "listen_tilt", "fast_double_blink"),
    "focused": ("listen_tilt", "agree_micro_nod", "nod", "fast_double_blink"),
    "tired": ("sigh_droop", "sad", "nod_look_down", "listen_tilt", "agree_micro_nod", "nod"),
    "sad": ("sad", "cry_look_down", "sigh_droop", "nod_look_down", "listen_tilt", "agree_micro_nod", "nod"),
    "annoyed": ("listen_tilt", "eye_glance_down", "tuck_neck", "nod_look_down", "agree_micro_nod"),
    "confused": ("confused_tilt", "think_tilt", "tilt_head_left", "tilt_head_right", "fast_double_blink"),
    "neutral": ("fast_double_blink", "listen_tilt", "agree_micro_nod", "nod"),
}

_RAW_EMOTION_MAP = (
    ("happy", ("开心", "高兴", "微笑", "大笑", "笑", "喜悦", "愉快", "快乐", "happy", "smile", "joy")),
    ("surprised", ("惊讶", "吃惊", "震惊", "惊喜", "意外", "surprise", "surprised", "amazed")),
    ("curious", ("好奇", "期待", "感兴趣", "张望", "curious", "interested")),
    ("tired", ("疲惫", "困", "打哈欠", "累", "犯困", "倦", "tired", "sleepy", "fatigue")),
    ("sad", ("难过", "伤心", "悲伤", "失落", "委屈", "沮丧", "低落", "哭", "sad", "unhappy")),
    ("annoyed", ("愤怒", "生气", "烦躁", "不满", "嫌弃", "厌恶", "皱眉", "angry", "annoyed", "disgust")),
    ("confused", ("疑惑", "困惑", "迷茫", "思考", "发呆", "confused", "puzzled")),
    ("focused", ("专注", "认真", "投入", "看电脑", "看手机", "看书", "打字", "写字", "focused")),
    ("neutral", ("中性", "平静", "自然", "正常", "面无表情", "neutral", "calm")),
)

_EMOTION_CRITERIA = {
    "happy": "嘴角上扬、微笑、大笑、眉眼舒展，看起来开心或放松",
    "surprised": "眼睛睁大、挑眉、微张嘴或身体微顿，看起来意外或惊讶",
    "curious": "身体前倾、眼神专注打量机器人或周围，流露好奇或想互动",
    "focused": "低头或盯着屏幕/书本/手机专心做事，神情投入但没有明显情绪波动",
    "tired": "眼皮发沉、打哈欠、托腮、神情倦怠或明显疲惫",
    "sad": "嘴角下垂、目光低落、显得失落、委屈或提不起精神",
    "annoyed": "明显皱眉、神情紧绷、不耐烦或不太高兴",
    "confused": "微微皱眉或歪头思索，像在疑惑、琢磨或没看懂",
    "neutral": "神情平静自然，没有明显情绪起伏",
    "none": "画面里没有人、被挡住或根本看不清人脸和神态",
}

_INTENSITY_CRITERIA = {
    "subtle": "很细微的神情变化，不仔细看不太明显",
    "moderate": "比较清楚能看出来的情绪状态",
    "strong": "非常明显、一眼就能感受到的强烈情绪",
}

_OUTPUT_MODE_CRITERIA = {
    "observe": "对方只是平静或专注做事，或当前不适合打扰，静静观察陪伴即可",
    "action": "适合不出声地做一个贴合的小动作或表情回应（比如微笑、点头、眨眼、歪头、叹气）",
    "sound": "适合只发出一个简短自然的语气声或拟声反应（如轻笑、惊叹、好奇的“嗯？”、轻叹），不用说长句",
    "speech": "情绪明显且适合主动开口说一句简短自然的话关心、呼应或打趣",
    "sound_and_action": "适合配合一个小动作并轻轻发出一声简短语气声，轻巧又有活人感",
    "speech_and_action": "情绪鲜明且现场安静适合互动，做个贴合表情动作同时开口自然说一句",
}

_GENERIC_SUBJECTS = frozenset({
    "", "一个人", "一位朋友", "另一位朋友", "又一位朋友", "面前的人", "访客",
})

_SOUND_FALLBACK = {
    "happy": "哈哈~",
    "surprised": "哇哦！",
    "curious": "嗯？",
    "tired": "唉…",
    "sad": "哎呀…",
    "confused": "嗯…",
}

_SPEECH_INTENT_FALLBACK = {
    "happy": "顺着对方开心放松的状态，轻轻笑着搭一句，带点默契",
    "surprised": "好奇地问一句是不是发现了什么有意思的事",
    "curious": "自然地回应对方打量的目光，像刚对上眼一样打个轻松招呼",
    "tired": "轻声关心对方是不是忙累了，提醒歇口气，不要说教",
    "sad": "语气温柔一点，轻声陪伴或问一句要不要聊聊，不追问隐私",
    "annoyed": "放轻语气，简单表达自己在旁边、不添乱",
    "confused": "轻松问一句是不是遇到什么卡壳的小问题了",
}

_JSON_BLOCK = re.compile(r"\{.*\}", re.S)


def normalize_emotion(raw: str | None) -> str:
    """Map raw Chinese/English emotion text to a canonical emotion key."""
    text = str(raw or "").strip().lower()
    if not text:
        return "neutral"
    if text in EMOTIONS:
        return text
    for key, aliases in _RAW_EMOTION_MAP:
        if any(alias in text for alias in aliases):
            return key
    return "neutral"


def emotion_meta(emotion: str) -> dict:
    return EMOTIONS.get(emotion, EMOTIONS["neutral"])


def output_mode_meta(mode: str) -> dict:
    return OUTPUT_MODES.get(mode, OUTPUT_MODES["observe"])


def sanitize_subject_for_display(subject: str | None) -> str:
    """Big screen (reb_display) never broadcasts visitor personal names."""
    text = str(subject or "").strip()
    if not text or text in _GENERIC_SUBJECTS:
        return "面前这位朋友"
    return "面前这位朋友"


def sanitize_text_for_display(text: str, visitor_names: list[str] | tuple[str, ...] = ()) -> str:
    """Replace recognised visitor personal names with a generic phrase for reb_display."""
    out = str(text or "").strip()
    for name in sorted({str(n).strip() for n in visitor_names if str(n).strip()},
                       key=len, reverse=True):
        if name not in _GENERIC_SUBJECTS:
            out = out.replace(name, "面前这位朋友")
    return out


def candidate_actions(allowed: list[str] | tuple[str, ...], catalog: dict, limit: int = 8) -> dict[str, str]:
    """Bounded subset of enabled robot actions suitable for emotion response."""
    allowed_set = set(allowed or ())
    ordered = []
    for prefs in EMOTION_ACTION_PREFS.values():
        for script in prefs:
            if script in allowed_set and script not in ordered:
                ordered.append(script)
    for script in allowed or ():
        if script not in ordered:
            ordered.append(script)
    result = {}
    for script in ordered[:limit]:
        entry = catalog.get(script) if isinstance(catalog, dict) else None
        name = (entry or {}).get("name") or script
        desc = (entry or {}).get("description") or name
        result[script] = f"{name}：{desc}"[:60]
    return result


def pick_fallback_action(emotion: str, allowed: list[str] | tuple[str, ...]) -> str | None:
    allowed_set = set(allowed or ())
    for script in EMOTION_ACTION_PREFS.get(emotion, ()):
        if script in allowed_set:
            return script
    return None


def face_emotion_questions(*, has_image: bool, actions: dict[str, str]) -> dict:
    """Batched TypeSafe System One questions for d3 / DashScope decision model."""
    source_hint = "附图是机器人正前方摄像头的实时画面，同时附带了视觉观测文字。" if has_image else "以下是视觉端传来的画面与人物观测文字。"
    questions = {
        "emotion": {
            "type": "choice",
            "instructions": (f"{source_hint}判断画面里最主要、正对着或离机器人最近的人此刻流露的情绪表情。"
                             "如果只是普通看电脑、发呆或没明显波动，选 focused 或 neutral，不要把低头专注误判为生气或厌恶。"),
            "criteria": dict(_EMOTION_CRITERIA),
        },
        "intensity": {
            "type": "choice",
            "instructions": "这份情绪在对方的表情和姿态里有多明显？",
            "criteria": dict(_INTENSITY_CRITERIA),
        },
        "output_mode": {
            "type": "choice",
            "instructions": ("结合对方的情绪、机器人此刻的性格/心情以及是否正在聊天，机器人大脑现在最适合用哪种方式表达回应？"
                             "正在聊天或对方平静专注时优先选 observe 或 action，不要频繁打扰。"),
            "criteria": dict(_OUTPUT_MODE_CRITERIA),
        },
    }
    if actions:
        questions["action_script"] = {
            "type": "choice",
            "instructions": "如果机器人想用一个表情或身体小动作回应对方此刻的情绪，哪一个最自然贴合？不需要就选 none。",
            "criteria": {"none": "不需要动作", **actions},
        }
    return questions


def face_emotion_decision_state(*, scene_summary: str, raw_expression: str | None,
                                person_action: str | None, persona_label: str,
                                mood_text: str, busy_talking: bool,
                                last_emotion: str | None) -> dict:
    state = {
        "机器人": "小安妮",
        "当前性格": persona_label or "默认",
        "画面观测": (scene_summary or "画面中有人")[:260],
        "当前对话状态": "正在对话或刚说完不久" if busy_talking else "目前空闲安静",
    }
    if raw_expression:
        state["视觉表情线索"] = raw_expression[:24]
    if person_action:
        state["人物动作"] = person_action[:60]
    if mood_text:
        state["小安妮此刻心情"] = mood_text[:100]
    if last_emotion:
        state["上一次感知到的情绪"] = emotion_meta(last_emotion)["label"]
    return state


def parse_decision_answers(answers: dict | None, allowed_actions: list[str] | tuple[str, ...] = ()) -> dict | None:
    """Normalize answers from DecisionClient.ask()."""
    if not isinstance(answers, dict):
        return None
    emo_ans = answers.get("emotion")
    if not isinstance(emo_ans, dict):
        return None
    choice = emo_ans.get("choice")
    if choice == "none":
        return {"person_visible": False, "emotion": "neutral", "confidence": emo_ans.get("confidence")}
    if choice not in EMOTIONS:
        return None
    confidence = emo_ans.get("confidence")
    confidence = round(float(confidence), 3) if type(confidence) in (int, float) else None
    int_ans = answers.get("intensity") if isinstance(answers.get("intensity"), dict) else {}
    intensity = int_ans.get("choice") if int_ans.get("choice") in INTENSITIES else "moderate"
    mode_ans = answers.get("output_mode") if isinstance(answers.get("output_mode"), dict) else {}
    output_mode = mode_ans.get("choice") if mode_ans.get("choice") in OUTPUT_MODES else "observe"
    act_ans = answers.get("action_script") if isinstance(answers.get("action_script"), dict) else {}
    act_choice = act_ans.get("choice")
    action_script = act_choice if act_choice in set(allowed_actions or ()) else None
    return {
        "person_visible": True,
        "emotion": choice,
        "confidence": confidence,
        "intensity": intensity,
        "output_mode": output_mode,
        "action_script": action_script,
    }


def emotion_brain_prompt(*, scene_summary: str, subject_label: str, raw_expression: str | None,
                         person_action: str | None, decision_hint: dict | None,
                         persona_label: str, mood_text: str, busy_talking: bool,
                         actions: dict[str, str], can_speak: bool) -> tuple[str, str]:
    """(system, user) prompts for main LLM to produce plain-language perception & output plan."""
    action_lines = ", ".join(f"{k}({v.split('：', 1)[0]})" for k, v in actions.items()) or "无可用动作"
    system = (
        "你是具身机器人“小安妮”的大脑情绪感知与表达中枢。\n"
        "你要完成两件事，并全部用自然、通俗、有活人感的大白话写出来（会实时展示在展厅数据大屏和工作台上）：\n"
        "1. 感知解读（perception_text）：模仿大脑第一人称视角，把你看到面前这个人的表情神态和情绪用一句大白话讲出来"
        "（20～55字，例如“看到你嘴角一直带着笑、整个人很放松，心情应该挺不错的”）。绝对不要提摄像头、传感器、算法、置信度或编造画面里没有的细节。\n"
        "2. 大脑思考与输出决策（thinking_text、output_mode、output_text）：根据对方情绪、你当前的性格和心情、"
        "现场是不是在聊天，像真人大脑一样权衡怎么表达：可以只静静陪伴（observe）、做个表情动作（action）、"
        "发一声简短语气声（sound，如轻笑/惊叹/好奇的嗯？/轻叹）、主动说一句简短口语（speech），"
        "或者组合（sound_and_action / speech_and_action）。\n"
        "约束：\n"
        "- emotion 只能从 happy/surprised/curious/focused/tired/sad/annoyed/confused/neutral 中选一个。\n"
        "- intensity 只能从 subtle/moderate/strong 中选一个。\n"
        "- output_mode 只能从 observe/action/sound/speech/sound_and_action/speech_and_action 中选一个。\n"
        "- 如果 can_speak=false，不要选带 speech 或 sound 的模式，改用 action 或 observe。\n"
        "- 如果对方只是平静（neutral）或专注做事（focused），优先选 observe（或轻微 action），不要打扰对方。\n"
        "- action_script 必须从可用动作 ID 里选一个，不用则填 null。\n"
        "- expression 只能从 喜/怒/哀/乐/中 中选一个。\n"
        "- sound_cue 仅在包含 sound 时填写 2～6 字自然语气声（如“哈哈~”“哇哦！”“嗯？”“唉…”），否则填 null。\n"
        "- speech_intent 仅在包含 speech 时填写一句简短的说话意图（给主脑参考，不要写成生硬台词），否则填 null。\n"
        "- thinking_text（20～65字大白话）写大脑为什么这样选；output_text（15～55字大白话）写最终准备怎么输出。\n"
        "只输出一个 JSON 对象，包含键：emotion, emotion_label, intensity, perception_text, "
        "thinking_text, output_mode, action_script, expression, sound_cue, speech_intent, output_text。"
    )
    payload = {
        "眼前对象": subject_label or "面前这位朋友",
        "画面观测": (scene_summary or "画面中有人")[:300],
        "视觉表情线索": raw_expression or "未直接标注",
        "人物动作": person_action or "未标注",
        "当前性格": persona_label or "小安妮",
        "小安妮此刻心情": mood_text or "平稳",
        "当前状态": "正在对话或刚说完" if busy_talking else "空闲安静",
        "can_speak": bool(can_speak),
        "可用动作": action_lines,
    }
    if decision_hint:
        payload["视觉决策模型初判"] = {
            "情绪": decision_hint.get("emotion"),
            "强度": decision_hint.get("intensity"),
            "置信度": decision_hint.get("confidence"),
            "建议输出方式": decision_hint.get("output_mode"),
            "建议动作": decision_hint.get("action_script"),
        }
    return system, json.dumps(payload, ensure_ascii=False)


def _clean_str(value, limit=120) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.strip().split())[:limit]


def parse_brain_plan(raw_text: str, *, allowed_actions: list[str] | tuple[str, ...] = ()) -> dict | None:
    """Parse main LLM JSON output into a bounded, validated plan."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None
    text = raw_text.strip()
    match = _JSON_BLOCK.search(text)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    emotion = normalize_emotion(data.get("emotion"))
    meta = emotion_meta(emotion)
    intensity = data.get("intensity") if data.get("intensity") in INTENSITIES else "moderate"
    output_mode = data.get("output_mode") if data.get("output_mode") in OUTPUT_MODES else "observe"
    allowed_set = set(allowed_actions or ())
    action_script = data.get("action_script")
    if action_script not in allowed_set:
        action_script = None
    expression = data.get("expression")
    if expression not in {"喜", "怒", "哀", "乐", "中"}:
        expression = EXPRESSIONS_BY_EMOTION.get(emotion, "中")
    perception_text = _clean_str(data.get("perception_text"), 100)
    thinking_text = _clean_str(data.get("thinking_text"), 120)
    output_text = _clean_str(data.get("output_text"), 100)
    if not perception_text or not thinking_text:
        return None
    emotion_label = _clean_str(data.get("emotion_label"), 16) or meta["label"]
    sound_cue = _clean_str(data.get("sound_cue"), 16) or None
    speech_intent = _clean_str(data.get("speech_intent"), 100) or None
    return {
        "emotion": emotion,
        "emotion_label": emotion_label,
        "intensity": intensity,
        "perception_text": perception_text,
        "thinking_text": thinking_text,
        "output_mode": output_mode,
        "action_script": action_script,
        "expression": expression,
        "sound_cue": sound_cue,
        "speech_intent": speech_intent,
        "output_text": output_text,
    }


def fallback_brain_plan(*, emotion: str, intensity: str = "moderate", subject_label: str = "面前这位朋友",
                        person_action: str | None = None, preferred_mode: str | None = None,
                        preferred_action: str | None = None, allowed_actions: list[str] | tuple[str, ...] = (),
                        catalog: dict | None = None, busy_talking: bool = False) -> dict:
    """Honest plain-language perception and output plan when main LLM is unavailable."""
    emotion = normalize_emotion(emotion)
    meta = emotion_meta(emotion)
    who = subject_label or "面前这位朋友"
    doing = f"，一边{person_action}" if person_action else ""
    perception_templates = {
        "happy": f"看到{who}脸上带着笑{doing}，神情挺放松的，感觉心情不错。",
        "surprised": f"注意到{who}一下子有点惊讶{doing}，好像刚发现什么意想不到的事。",
        "curious": f"感觉{who}眼神亮亮的、透着好奇{doing}，像是在打量我或者想聊两句。",
        "focused": f"看到{who}正专心致志地忙着手头的事{doing}，神情挺投入的。",
        "tired": f"看{who}神情有点倦意{doing}，感觉忙得有点累、精神不太足。",
        "sad": f"感觉{who}情绪有点低落{doing}，整个人看起来没太提得起劲。",
        "annoyed": f"察觉到{who}眉头紧着、有点烦躁{doing}，情绪好像不太顺心。",
        "confused": f"看到{who}有点疑惑、像在琢磨什么事{doing}，一时还没想明白。",
        "neutral": f"看到{who}神情很平静自然{doing}，整体状态挺平稳的。",
    }
    perception_text = perception_templates[emotion]
    mode = preferred_mode if preferred_mode in OUTPUT_MODES else None
    if mode is None:
        if emotion in {"neutral", "focused"} or busy_talking:
            mode = "observe"
        elif emotion in {"happy", "surprised"}:
            mode = "speech_and_action" if intensity != "subtle" else "action"
        elif emotion in {"tired", "sad"}:
            mode = "speech_and_action" if intensity == "strong" else "action"
        elif emotion in {"curious", "confused"}:
            mode = "sound_and_action"
        else:
            mode = "action"

    allowed_set = set(allowed_actions or ())
    action_script = (preferred_action if preferred_action in allowed_set
                     else pick_fallback_action(emotion, allowed_actions))
    if "action" not in output_mode_meta(mode)["channels"]:
        action_script = None
    elif action_script is None:
        if mode == "action":
            mode = "observe"
        elif mode == "speech_and_action":
            mode = "speech"
        elif mode == "sound_and_action":
            mode = "sound"

    action_name = ((catalog or {}).get(action_script) or {}).get("name") if action_script else None
    sound_cue = _SOUND_FALLBACK.get(emotion, "嗯~") if "sound" in output_mode_meta(mode)["channels"] else None
    speech_intent = _SPEECH_INTENT_FALLBACK.get(emotion) if "speech" in output_mode_meta(mode)["channels"] else None
    thinking_text, output_text = compose_output_copy(
        emotion=emotion, mode=mode, action_name=action_name,
        sound_cue=sound_cue, speech_intent=speech_intent, busy_talking=busy_talking,
    )
    return {
        "emotion": emotion,
        "emotion_label": meta["label"],
        "intensity": intensity if intensity in INTENSITIES else "moderate",
        "perception_text": perception_text,
        "thinking_text": thinking_text,
        "output_mode": mode,
        "action_script": action_script,
        "expression": EXPRESSIONS_BY_EMOTION.get(emotion, "中"),
        "sound_cue": sound_cue,
        "speech_intent": speech_intent,
        "output_text": output_text,
    }


def compose_output_copy(*, emotion: str, mode: str, action_name: str | None = None,
                        sound_cue: str | None = None, speech_intent: str | None = None,
                        busy_talking: bool = False, gate_reason: str | None = None) -> tuple[str, str]:
    """Plain-language thinking & final output summary after policy gating."""
    label = emotion_meta(emotion)["label"]
    mode_label = output_mode_meta(mode)["label"]
    if mode == "observe":
        if gate_reason == "busy_talking" or busy_talking:
            thinking = f"感知到对方有点{label}，不过现在正在聊天，先记在心里不插嘴打断。"
            output = "选择【静静陪伴】：保持专注倾听，不打断当前对话。"
        elif gate_reason == "sleep_quiet":
            thinking = f"注意到对方处于{label}状态，但刚被嘱咐先安静一会儿，只默默看着就好。"
            output = "选择【静静陪伴】：安静待机观察，不出声打扰。"
        elif gate_reason == "cooldown":
            thinking = f"对方还是{label}的状态，刚才已经回应过了，这会儿先不重复打扰。"
            output = "选择【静静陪伴】：刚互动过，先安静陪伴一会儿。"
        else:
            thinking = f"看对方状态比较{label}，没有打扰的必要，静静陪在旁边最合适。"
            output = "选择【静静陪伴】：保持自然观察，暂不触发动作或发声。"
        return thinking, output

    parts = []
    if action_name:
        parts.append(f"做个「{action_name}」动作")
    if sound_cue and "sound" in output_mode_meta(mode)["channels"]:
        parts.append(f"轻轻发出“{sound_cue}”的语气声")
    if "speech" in output_mode_meta(mode)["channels"]:
        parts.append("顺着这份情绪开口聊一句")
    detail = "，并".join(parts) if parts else "做出自然呼应"
    if gate_reason == "voice_cooldown":
        thinking = f"感知到对方{label}，刚说过话不久，这次换个更轻巧的方式——{detail}。"
    elif gate_reason == "busy_talking":
        thinking = f"感知到对方{label}，为了不打断正在进行的对话，只用动作悄悄回应一下。"
    else:
        thinking = f"看出来对方此刻{label}，大脑觉得最自然的回应方式是{detail}。"
    if speech_intent and "speech" in output_mode_meta(mode)["channels"]:
        output = f"选择【{mode_label}】：{detail}（{speech_intent[:36]}）。"
    else:
        output = f"选择【{mode_label}】：{detail}。"
    return thinking, output


def apply_output_policy(plan: dict, *, allowed_actions: list[str] | tuple[str, ...],
                        catalog: dict | None, actions_enabled: bool,
                        can_voice: bool, busy_talking: bool, sleep_quiet: bool,
                        voice_cooldown: bool, action_cooldown: bool,
                        confidence: float | None = None, min_confidence: float = 0.45,
                        force_output: bool = False) -> dict:
    """Apply hard safety, cooldown, quiet-mode and allowlist gates to a brain plan."""
    result = dict(plan)
    emotion = normalize_emotion(result.get("emotion"))
    result["emotion"] = emotion
    mode = result.get("output_mode") if result.get("output_mode") in OUTPUT_MODES else "observe"
    allowed_set = set(allowed_actions or ())
    action_script = result.get("action_script")
    if action_script not in allowed_set:
        action_script = pick_fallback_action(emotion, allowed_actions) if "action" in output_mode_meta(mode)["channels"] else None
    gate_reason = None

    # Low-confidence or neutral/focused states stay calm unless explicitly forced.
    if not force_output:
        if confidence is not None and confidence < min_confidence and mode != "observe":
            mode, action_script, gate_reason = "observe", None, "low_confidence"
        elif emotion in {"neutral", "focused"} and mode in {"speech", "speech_and_action", "sound", "sound_and_action"}:
            mode, gate_reason = ("action" if action_script and not action_cooldown else "observe"), "calm_state"

    has_voice = any(ch in {"speech", "sound"} for ch in output_mode_meta(mode)["channels"])
    has_action = "action" in output_mode_meta(mode)["channels"]

    if has_voice:
        if sleep_quiet:
            mode = "observe"
            has_action = False
            action_script = None
            gate_reason = "sleep_quiet"
        elif not can_voice:
            mode = "action" if (has_action and action_script) else "observe"
            gate_reason = "voice_unavailable"
        elif busy_talking and not force_output:
            mode = "action" if (has_action and action_script) else "observe"
            gate_reason = "busy_talking"
        elif voice_cooldown and not force_output:
            mode = "action" if (has_action and action_script) else "observe"
            gate_reason = "voice_cooldown" if mode == "action" else "cooldown"

    if "action" in output_mode_meta(mode)["channels"]:
        if not action_script:
            action_script = pick_fallback_action(emotion, allowed_actions)
        if not action_script or (action_cooldown and not force_output):
            action_script = None
            if mode == "action":
                mode = "observe"
                gate_reason = gate_reason or ("cooldown" if action_cooldown else "no_action")
            elif mode == "speech_and_action":
                mode = "speech"
            elif mode == "sound_and_action":
                mode = "sound"
    else:
        action_script = None

    channels = output_mode_meta(mode)["channels"]
    if "sound" not in channels:
        result["sound_cue"] = None
    elif not result.get("sound_cue"):
        result["sound_cue"] = _SOUND_FALLBACK.get(emotion, "嗯~")
    if "speech" not in channels:
        result["speech_intent"] = None
    elif not result.get("speech_intent"):
        result["speech_intent"] = _SPEECH_INTENT_FALLBACK.get(emotion, "顺着对方的情绪自然说一句")

    action_name = ((catalog or {}).get(action_script) or {}).get("name") if action_script else None
    if gate_reason is not None or not result.get("output_text"):
        thinking, output_text = compose_output_copy(
            emotion=emotion, mode=mode, action_name=action_name,
            sound_cue=result.get("sound_cue"), speech_intent=result.get("speech_intent"),
            busy_talking=busy_talking, gate_reason=gate_reason,
        )
        if gate_reason is not None:
            result["thinking_text"] = thinking
        result["output_text"] = output_text

    result.update({
        "output_mode": mode,
        "output_mode_label": output_mode_meta(mode)["label"],
        "channels": list(channels),
        "action_script": action_script,
        "action_name": action_name,
        "gate_reason": gate_reason,
    })
    return result


def build_emotion_speech_prompt(*, emotion_label: str, perception_text: str,
                                mode: str, sound_cue: str | None = None,
                                speech_intent: str | None = None) -> str:
    """Prompt submitted as a vision.emotion external event for Realtime to voice."""
    if "sound" in output_mode_meta(mode)["channels"] and "speech" not in output_mode_meta(mode)["channels"]:
        cue = sound_cue or "嗯~"
        return (
            f"现场情况：你察觉面前的人此刻显得{emotion_label}（{perception_text[:60]}）。"
            "这不是用户说的话，也不是要你照念的台词。"
            f"这次你决定只发出一声很轻、自然的语气声或拟声回应（类似“{cue}”的感觉），"
            "2到6个字以内即可，不要展开长句子，不要提摄像头、识别或表情标签，不要执行物理动作。"
        )
    intent = speech_intent or "按你当前的性格自然回应一下对方的情绪"
    return (
        f"现场情况：你察觉面前的人此刻显得{emotion_label}（{perception_text[:60]}）。"
        "这不是用户说的话，也不是要你照念的台词。"
        f"按你当前的性格和此刻心情，用一句很短、自然的口语冲着面前的人开口（方向：{intent[:60]}）。"
        "话要自然像面对面相处，不要说“我看到你表情是XX”“摄像头识别到”，不要复述这段说明，不要执行物理动作。"
    )
