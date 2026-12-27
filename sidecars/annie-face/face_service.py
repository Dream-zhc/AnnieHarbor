"""Annie 表情旁路（Windows 外挂，和语种旁路一样独立运行，2026-12-11，分支 test/audio2face）。

每台机器人一个 Room：只读订阅 <room>/reb_tts 里主脑发出的 24 kHz TTS PCM（和扬声器、嘴型服务收到的是同一份），
按块交给表情引擎（显卡上单线程依次推理）算出 52 个 ARKit 表情权重（每秒 30 帧），按 reb_tts 的采样游标
打好时间，发到同一个 Room 的 reb_sam。引擎二选一（config.json 的 engine）：
  a2f  NVIDIA Audio2Face-3D（Claire v2.3.1，整张脸：嘴、下巴、脸颊、眉眼），install_a2f_win.ps1 装好
  lam  阿里 LAM-A2E（主要是嘴），install_win.ps1 自带
  {"type": "face_frames", ...}   每块一条（0.1～1 秒的声音）
  {"type": "face_stop", ...}     打断、清空、或者换成了新的一段回复
  {"type": "face_health", ...}   每 2 秒一条
工作台“表情预览”订阅 reb_sam，按扬声器报到 reb_voice 的播放进度取帧。只观察：不改声音、不碰嘴型服务，
不往 reb_tts 写任何东西。
"""

import asyncio
import base64
import functools
import json
import logging
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
TTS_RATE = 24000
FPS = 30
HOP = TTS_RATE // FPS  # 800 samples per frame
STEP = HOP * 3  # chunks are whole 0.1 s
MAX_GAP = TTS_RATE * 3  # a hole up to 3 s is silence; beyond it the reply restarts here
MAX_PENDING = TTS_RATE * 20
SUBSCRIBE = json.dumps({"type": "SUBSCRIBE", "data": {"types": ["*"]}})
SINGLETON_PORT = int(os.environ.get("FACE_SINGLETON_PORT", "37662"))
ARKIT_NAMES = (
    "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight", "cheekPuff",
    "cheekSquintLeft", "cheekSquintRight", "eyeBlinkLeft", "eyeBlinkRight", "eyeLookDownLeft",
    "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft", "eyeLookOutRight",
    "eyeLookUpLeft", "eyeLookUpRight", "eyeSquintLeft", "eyeSquintRight", "eyeWideLeft", "eyeWideRight",
    "jawForward", "jawLeft", "jawOpen", "jawRight", "mouthClose", "mouthDimpleLeft", "mouthDimpleRight",
    "mouthFrownLeft", "mouthFrownRight", "mouthFunnel", "mouthLeft", "mouthLowerDownLeft",
    "mouthLowerDownRight", "mouthPressLeft", "mouthPressRight", "mouthPucker", "mouthRight",
    "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper", "mouthSmileLeft",
    "mouthSmileRight", "mouthStretchLeft", "mouthStretchRight", "mouthUpperUpLeft", "mouthUpperUpRight",
    "noseSneerLeft", "noseSneerRight", "tongueOut",
)
INDEX = {name: i for i, name in enumerate(ARKIT_NAMES)}
DEFAULT_RETARGET = {"jaw_from_lower_down": 0.55, "jaw_from_shrug_upper": 0.15, "lower_down": 0.45,
                    "shrug_upper": 0.2, "upper_up": 0.7}
ENGINES = {"a2f": {"min_s": 0.1, "max_s": 0.5, "lookahead_s": 0.0},  # it waits for its own context
           "lam": {"min_s": 0.3, "max_s": 1.0, "lookahead_s": 0.2}}
A2F_RATE = 16000
# Claire's solve opens the jaw little, talks through stretched lips and closes b/p/m by pressing and
# rolling the lips over a jaw that stays a little open. A generic ARKit head (and a servo jaw) needs the
# jaw to open and the lips to meet: see a2f_mapping. Multipliers per channel, Left/Right included.
A2F_RETARGET = {"mouthStretch": 0.4, "mouthShrugUpper": 0.4, "mouthRollLower": 0.4, "mouthRollUpper": 0.4,
                "mouthLowerDown": 1.6, "mouthUpperUp": 1.3, "eyeWide": 0.5,
                # This voice can score as angry even on cheerful speech. Soften automatic frowns,
                # especially when smiling. Explicit reactions in the preview retain their full range.
                "browDown": 0.45, "noseSneer": 0.55, "mouthSmile": 0.8}
A2F_JAW = {"gain": 1.6, "max": 0.85}
A2F_SEAL = {"from": 0.25, "span": 0.15, "jaw_below": 0.4}
A2F_A2E = {"enabled": True, "window_s": 1.0, "skip": 2, "semantic_blend": 0.78}  # Audio2Emotion + cloud semantic blend
EMOTIONS = ("amazement", "anger", "cheekiness", "disgust", "fear", "grief", "joy", "outofbreath", "pain",
            "sadness")  # Audio2Face-3D's explicit emotions, in its order
# Cloud semantic emotions (from Annie speech_style / speech_expression / text cues) -> A2F 10-dim weights.
SEMANTIC_EMOTIONS = {
    "excited": {"joy": 0.92, "amazement": 0.24},
    "warm": {"joy": 0.58},
    "playful": {"cheekiness": 0.84, "joy": 0.44},
    "mischievously": {"cheekiness": 0.92, "joy": 0.38},
    "sarcastic": {"cheekiness": 0.74, "disgust": 0.16},
    "curious": {"amazement": 0.68, "joy": 0.18},
    "amazed": {"amazement": 0.96, "joy": 0.20},
    "sad": {"sadness": 0.90, "grief": 0.35},
    "empathetic": {"sadness": 0.66, "grief": 0.20},
    "serious": {"anger": 0.24, "sadness": 0.16},
    "calm": {"joy": 0.16},
    "whispers": {"joy": 0.16, "cheekiness": 0.14},
    "angry": {"anger": 0.96, "disgust": 0.20},
    "scornful": {"disgust": 0.78, "anger": 0.32, "cheekiness": 0.26},
    "shy": {"joy": 0.42, "fear": 0.14},
    "tired": {"sadness": 0.48, "outofbreath": 0.25},
    "bored": {"sadness": 0.36, "disgust": 0.14},
    "reluctantly": {"sadness": 0.45, "fear": 0.14},
    "喜": {"joy": 0.88},
    "乐": {"joy": 0.95, "cheekiness": 0.28},
    "怒": {"anger": 0.96, "disgust": 0.20},
    "哀": {"sadness": 0.92, "grief": 0.36},
    "中": {},
}
SEMANTIC_SOUND_BOOSTS = {
    "laughing": {"joy": 0.95, "cheekiness": 0.30},
    "giggles": {"joy": 0.82, "cheekiness": 0.40},
    "snorts": {"cheekiness": 0.55},
    "sighing": {"sadness": 0.62, "outofbreath": 0.32},
    "gasp": {"amazement": 0.90, "fear": 0.22},
}
SOUND_DEFAULT_EMOTION = {
    "laughing": "excited",
    "giggles": "playful",
    "snorts": "mischievously",
    "sighing": "sad",
    "gasp": "amazed",
}
POSITIVE_SEMANTICS = frozenset({"excited", "warm", "playful", "mischievously", "curious", "amazed", "calm", "shy", "喜", "乐"})
ANGRY_SEMANTICS = frozenset({"angry", "scornful", "怒"})
SAD_SEMANTICS = frozenset({"sad", "empathetic", "哀"})
AMAZED_SEMANTICS = frozenset({"amazed", "curious"})
_EMPATHY_RE = re.compile(r"别生气|不要生气|别太生气|消消气|别气[了嘛啦呀]|别难过|别太难过|别难受|别伤心|确实难受|挺难受|好难受|心疼|抱抱|受委屈|委屈你|辛苦了|抱歉|对不起|别担心|别哭|没关系的|安慰你")
_ANGRY_RE = re.compile(r"气死|好气|真气人|生气了|我生气|太气|讨厌死|太过分|不许这样|烦死了|可恶|气呼呼|气鼓鼓|凶你|哼[，,！!]|不理你了|别惹我")
_SAD_RE = re.compile(r"叹口气|叹了口气|唉[，,！!]|好难过|真难过|好伤心|真伤心|伤心了|好遗憾|太可惜|真可惜|好失落|失落|好孤单|想哭|呜呜|好委屈|不开心|不高兴|闷闷的")
_AMAZED_RE = re.compile(r"天哪|天啊|哇塞|哇[！!]|居然|竟然|没想到|真的假的|太厉害|不可思议|好惊|吓我一跳|不会吧")
_SHY_RE = re.compile(r"害羞|不好意思|脸红|夸得我|别这么夸|羞死|怪不好意思")
_MISCHIEF_RE = re.compile(r"坏笑|斗嘴|捉弄|嘿嘿|哼哼|偷笑|逗你|小秘密|捉迷藏|略略略")
_EXCITED_RE = re.compile(r"太好[啦了]|太棒[啦了]|好棒|好开心|真开心|精神了|哈哈|嘻嘻|开心死|太赞了|真不错|好耶|好喜欢|真好玩|太好玩")
_CURIOUS_RE = re.compile(r"咦|诶[？?]|好奇怪|怎么回事|真的吗[？?]|为什么呀|这是什?么|这是啥|啥情况|好奇")
_TIRED_RE = re.compile(r"好困|困死了|打哈欠|好累啊|累死了|没精神|犯困")
_BORED_RE = re.compile(r"好无聊|真无聊|无聊死了|没意思|一点也不好玩")
_WARM_RE = re.compile(r"陪你聊|陪着你|好好休息|照顾好自己|别饿着|暖心|贴心|有我在|放心吧")
_PLAYFUL_RE = re.compile(r"那当然|小菜一碟|我可厉害|夸夸我|得意|猜猜看")
# Strip A-not-A questions ("开不开心", "好不好玩") and explicit negations/double-negations ("我没有生气了",
# "我并没有不开心", "别害羞") before emotion matching so neutral questions/denials never misfire.
_A_NOT_A_RE = re.compile(r"开不开心|高不高兴|喜不喜欢|好不好玩|生不生气|难不难过|伤不伤心|惊不惊讶|害不害羞|无不无聊")
_DOUBLE_NEG_POS_RE = re.compile(
    r"(?:并没有|才没有|没有|可没|没|并不是|不是|哪有|怎么会|不算)(?:真)?(?:一点也不|不太|不)(?:太)?(?:开心|高兴|好玩|喜欢|精神|厉害|棒|不错)"
)
_NEGATED_NEG_RE = re.compile(
    r"(?:并没有|才没有|没有|可没|没|并不是|不是|不会|才不|绝不|并不|一点也不|怎么会|哪有|不算|不太|不|别|不要|不用|没(?:什么|啥)好|谈不上|算不上)"
    r"(?:真)?(?:生气了?|气死|气人|气呼呼|气鼓鼓|讨厌死?|烦死了?|伤心了?|难过|委屈|遗憾|失落|孤单|惊讶|吃惊|震惊|惊|无聊|困死了?|好困|累死了?|好累|坏笑|害羞|不好意思|脸红)"
)
_NEGATED_POS_RE = re.compile(
    r"(?:一点也不|不太|不)(?:太)?(?:开心|高兴|好玩|喜欢|精神|厉害|棒|不错)"
)
_CLAUSE_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;\n]*")
log = logging.getLogger("face")


def load_config(path=None):
    path = path or os.environ.get("FACE_CONFIG") or HERE / "config.json"
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    config["room_root"] = (os.environ.get("FACE_ROOM_ROOT") or config["room_root"]).rstrip("/")
    config["robots"] = [r for r in config["robots"] if r.get("enabled", True)]
    if not config["robots"]:
        raise ValueError("config.json 里没有启用的机器人")
    rooms = [r["room"] for r in config["robots"]]
    if len(set(rooms)) != len(rooms):
        raise ValueError("一个 Room 只能对应一台机器人")
    engine = config.setdefault("engine", "a2f")
    if engine not in ENGINES:
        raise ValueError(f"engine 只能是 {'/'.join(ENGINES)}")
    settings = config.setdefault(engine, {})
    chunk = config["chunk"] = dict(settings.get("chunk", {}))
    for name, low, high in (("min_s", 0.1, 1.0), ("max_s", 0.1, 1.5), ("lookahead_s", 0.0, 0.5)):
        value = float(chunk.get(name, ENGINES[engine][name]))
        if not low <= value <= high or abs(value * 10 - round(value * 10)) > 1e-6:
            raise ValueError(f"chunk.{name} 要在 {low}～{high} 秒之间，且是 0.1 秒的整数倍")
        chunk[name] = value
    if chunk["min_s"] > chunk["max_s"]:
        raise ValueError("chunk.min_s 不能大于 chunk.max_s")
    if chunk["max_s"] + chunk["lookahead_s"] > 1.8:  # the model looks at 2.13 s, keep 0.27 s of context
        raise ValueError("chunk.max_s 加 chunk.lookahead_s 不能超过 1.8 秒")
    if engine == "lam":
        settings["retarget"] = {**DEFAULT_RETARGET, **settings.get("retarget", {})}
    else:
        emotion = settings.setdefault("emotion", {})
        unknown = set(emotion) - set(EMOTIONS)
        if unknown or not all(0 <= float(v) <= 1 for v in emotion.values()):
            raise ValueError(f"a2f.emotion 只认 {', '.join(EMOTIONS)}，取值 0～1")
        retarget = settings["retarget"] = {**A2F_RETARGET, **settings.get("retarget", {})}
        for name, value in retarget.items():
            if not ({name, name + "Left", name + "Right"} & set(ARKIT_NAMES)) or not 0 <= float(value) <= 3:
                raise ValueError(f"a2f.retarget 的 {name} 不是 ARKit 表情基，或倍数不在 0～3")
        a2e = settings["a2e"] = {**A2F_A2E, **settings.get("a2e", {})}
        if (not isinstance(a2e["enabled"], bool) or type(a2e["skip"]) is not int
                or not 0.5 <= float(a2e["window_s"]) <= 3.75 or not 0 <= a2e["skip"] <= 30
                or not 0.0 <= float(a2e["semantic_blend"]) <= 1.0):
            raise ValueError("a2f.a2e.enabled 要用布尔值，window_s 在 0.5～3.75 秒，skip 为 0～30，semantic_blend 在 0～1")
        jaw = settings["jaw"] = {**A2F_JAW, **settings.get("jaw", {})}
        seal = settings["seal"] = {**A2F_SEAL, **settings.get("seal", {})}
        if not (0 < jaw["gain"] <= 3 and 0 < jaw["max"] <= 1 and 0 <= seal["from"] < 1 and seal["span"] > 0
                and 0 < seal["jaw_below"] <= 1):
            raise ValueError("a2f.jaw / a2f.seal 的取值不对")
    return config


def semantic_emotion_vector(emotion, sound_tags=(), base=None):
    """Maps cloud semantic emotion + paralinguistic sound tags into Audio2Face's 10-dim vector."""
    vec = np.zeros(len(EMOTIONS), np.float32) if base is None else np.asarray(base, np.float32).copy()
    profile = SEMANTIC_EMOTIONS.get(emotion) if isinstance(emotion, str) else None
    if profile:
        vec.fill(0.0)
        for name, level in profile.items():
            vec[EMOTIONS.index(name)] = max(vec[EMOTIONS.index(name)], float(level))
    for tag in sound_tags or ():
        for name, level in SEMANTIC_SOUND_BOOSTS.get(tag, {}).items():
            vec[EMOTIONS.index(name)] = max(vec[EMOTIONS.index(name)], float(level))
    return np.clip(vec, 0.0, 1.0)


def _match_clause_semantic(clause):
    """Negation-aware Chinese emotion matcher for one clause."""
    if not clause:
        return None
    if _EMPATHY_RE.search(clause):
        return "empathetic"
    cleaned = _A_NOT_A_RE.sub("", clause)
    cleaned = _DOUBLE_NEG_POS_RE.sub("", cleaned)
    cleaned = _NEGATED_NEG_RE.sub("", cleaned)
    if _BORED_RE.search(cleaned):
        return "bored"
    if _NEGATED_POS_RE.search(cleaned):
        return "sad"
    if _ANGRY_RE.search(cleaned):
        return "angry"
    if _SAD_RE.search(cleaned):
        return "sad"
    if _SHY_RE.search(cleaned):
        return "shy"
    if _AMAZED_RE.search(cleaned):
        return "amazed"
    if _MISCHIEF_RE.search(cleaned):
        return "mischievously"
    if _EXCITED_RE.search(cleaned):
        return "excited"
    if _TIRED_RE.search(cleaned):
        return "tired"
    if _CURIOUS_RE.search(cleaned):
        return "curious"
    if _PLAYFUL_RE.search(cleaned):
        return "playful"
    if _WARM_RE.search(cleaned):
        return "warm"
    return None


def infer_text_semantic(text, explicit_emotion=None, sound_tags=()):
    """Zero-latency, negation-aware Chinese cue fallback/refinement when reb_tts omits or flattens emotion."""
    text = text.strip() if isinstance(text, str) else ""
    clauses = [c.strip() for c in _CLAUSE_RE.findall(text) if len(c.strip()) >= 2] if text else []
    # Main brain maps distressed/angry-user replies to 'serious' for TTS tone safety;
    # when Annie's actual words are comforting/empathizing, express empathetic concern on the face.
    if explicit_emotion == "serious":
        if text and _EMPATHY_RE.search(text):
            return "empathetic"
        if text and _ANGRY_RE.search(_NEGATED_NEG_RE.sub("", _A_NOT_A_RE.sub("", text))):
            return "angry"
        return "serious"
    if explicit_emotion and explicit_emotion not in ("neutral", "中"):
        return explicit_emotion
    for tag in reversed(sound_tags or ()):
        mapped = SOUND_DEFAULT_EMOTION.get(tag)
        if mapped:
            return mapped
    if not text:
        return None
    # Check the latest active sentence first so multi-sentence replies can shift mood mid-turn.
    for clause in reversed(clauses):
        found = _match_clause_semantic(clause)
        if found:
            return found
    return _match_clause_semantic(text)


def tts_semantic(message):
    """Extracts cloud (emotion, sound_tags) from a reb_tts packet, with Chinese text cue refinement."""
    if not isinstance(message, dict) or message.get("type") != "tts":
        return None, ()
    data = message.get("data") if isinstance(message.get("data"), dict) else {}
    raw_emotion = data.get("emotion")
    explicit = raw_emotion.strip() if isinstance(raw_emotion, str) and raw_emotion.strip() in SEMANTIC_EMOTIONS else None
    raw_sounds = data.get("sound_tags")
    sounds = tuple(
        tag for tag in (raw_sounds if isinstance(raw_sounds, list) else ())
        if isinstance(tag, str) and tag in SEMANTIC_SOUND_BOOSTS
    )
    text = data.get("text") if isinstance(data.get("text"), str) else ""
    emotion = infer_text_semantic(text, explicit, sounds)
    return emotion, sounds


def a2f_mapping(frames, settings, semantic_emotion=None):
    """Audio2Face-3D (Claire) weights -> a generic ARKit head. The lips count as sealed when Claire
    presses or rolls them over an almost closed jaw (her b/p/m): mouthClose then follows jawOpen, which
    closes the mouth on an ARKit head. The jaw itself opens wider (gain) but stops short of the limit."""
    retarget = {k: v for k, v in settings["retarget"].items() if k not in ("jawOpen", "mouthClose")}
    if semantic_emotion in ANGRY_SEMANTICS:
        retarget["browDown"] = max(float(retarget.get("browDown", 0.45)), 1.25)
        retarget["noseSneer"] = max(float(retarget.get("noseSneer", 0.55)), 1.0)
        retarget["mouthSmile"] = min(float(retarget.get("mouthSmile", 0.8)), 0.25)
    elif semantic_emotion in AMAZED_SEMANTICS:
        retarget["eyeWide"] = max(float(retarget.get("eyeWide", 0.5)), 1.15 if semantic_emotion == "amazed" else 0.85)
    elif semantic_emotion in SAD_SEMANTICS:
        retarget["mouthSmile"] = min(float(retarget.get("mouthSmile", 0.8)), 0.35)
    out = frames * multipliers(retarget)
    # Speech activity gate (0 on silent/zero frames, 1 during normal speech) keeps leading silence neutral.
    active = np.clip((frames.max(axis=1) - 0.02) / 0.08, 0.0, 1.0) if len(frames) else np.zeros(0, np.float32)
    if semantic_emotion in ANGRY_SEMANTICS:
        for side in ("Left", "Right"):
            out[:, INDEX["browDown" + side]] = np.maximum(out[:, INDEX["browDown" + side]], 0.46 * active)
            out[:, INDEX["mouthFrown" + side]] = np.maximum(out[:, INDEX["mouthFrown" + side]], 0.22 * active)
    elif semantic_emotion in SAD_SEMANTICS:
        inner_floor = 0.38 if semantic_emotion in ("sad", "哀") else 0.28
        frown_floor = 0.18 if semantic_emotion in ("sad", "哀") else 0.10
        out[:, INDEX["browInnerUp"]] = np.maximum(out[:, INDEX["browInnerUp"]] * 1.35, inner_floor * active)
        for side in ("Left", "Right"):
            out[:, INDEX["browDown" + side]] *= 0.25
            out[:, INDEX["mouthFrown" + side]] = np.maximum(out[:, INDEX["mouthFrown" + side]], frown_floor * active)
    elif semantic_emotion in AMAZED_SEMANTICS:
        brow_floor = 0.32 if semantic_emotion == "amazed" else 0.18
        out[:, INDEX["browInnerUp"]] = np.maximum(out[:, INDEX["browInnerUp"]] * 1.35, brow_floor * active)
        for side in ("Left", "Right"):
            out[:, INDEX["browOuterUp" + side]] = np.maximum(out[:, INDEX["browOuterUp" + side]] * 1.3, brow_floor * active)
            out[:, INDEX["browDown" + side]] *= 0.18
    elif semantic_emotion in POSITIVE_SEMANTICS:
        smile_floor = 0.22 if semantic_emotion in ("excited", "playful", "mischievously", "喜", "乐") else 0.12
        for side in ("Left", "Right"):
            out[:, INDEX["browDown" + side]] *= 0.15
            out[:, INDEX["noseSneer" + side]] *= 0.35
            out[:, INDEX["mouthSmile" + side]] = np.maximum(out[:, INDEX["mouthSmile" + side]] * 1.12, smile_floor * active)
            out[:, INDEX["cheekSquint" + side]] = np.maximum(out[:, INDEX["cheekSquint" + side]] * 1.15, 0.14 * active)
    for side in ("Left", "Right"):
        out[:, INDEX["browDown" + side]] *= 1 - 0.65 * np.clip(out[:, INDEX["mouthSmile" + side]], 0, 1)
    jaw = frames[:, INDEX["jawOpen"]]
    press = (frames[:, INDEX["mouthPressLeft"]] + frames[:, INDEX["mouthPressRight"]]) / 2
    roll = 0.6 * frames[:, INDEX["mouthRollLower"]] + 0.4 * frames[:, INDEX["mouthRollUpper"]]
    s, j = settings["seal"], settings["jaw"]
    seal = (np.clip((np.maximum(press, roll) - s["from"]) / s["span"], 0, 1)
            * np.clip((s["jaw_below"] - jaw) / 0.1, 0, 1))
    opened = np.clip(jaw * j["gain"], 0, j["max"])
    out[:, INDEX["jawOpen"]] = opened
    out[:, INDEX["mouthClose"]] = np.minimum(np.maximum(frames[:, INDEX["mouthClose"]] * j["gain"],
                                                        seal * opened), opened)
    return np.clip(out, 0.0, 1.0)


def multipliers(retarget):
    """{base name: k} -> one factor per ARKit channel ("mouthStretch" covers Left and Right)."""
    out = np.ones(len(ARKIT_NAMES), np.float32)
    for base, k in retarget.items():
        for name in (base, base + "Left", base + "Right"):
            if name in INDEX:
                out[INDEX[name]] = float(k)
    return out


def samples(seconds):
    return int(round(seconds * TTS_RATE))


def tts_event(message):
    """A reb_tts message as (kind, key, start_sample, pcm): kind is audio / stop / end / clear,
    or None for anything that is not the brain's TTS (and malformed packets)."""
    if not isinstance(message, dict):
        return None
    data = message.get("data") if isinstance(message.get("data"), dict) else {}
    cid, epoch = data.get("conversation_id"), data.get("stream_epoch")
    key = (cid, epoch) if isinstance(cid, str) and cid and type(epoch) is int and epoch >= 1 else None
    if message.get("type") == "tts.playback.clear":
        return ("clear", key, None, None)
    if message.get("type") != "tts" or key is None:
        return None
    start = data.get("start_sample")
    start = start if type(start) is int and start >= 0 else None
    if data.get("stop") is True:
        return ("stop", key, start, None)
    audio = data.get("audio")
    pcm = None
    if isinstance(audio, str) and audio:
        if (data.get("format") != "pcm_s16le" or data.get("sample_rate") != TTS_RATE
                or data.get("channels", 1) != 1 or start is None):
            return None
        try:
            raw = base64.b64decode(audio, validate=True)
        except ValueError:
            return None
        if not raw or len(raw) % 2:
            return None
        pcm = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    if data.get("stream_final") is True:
        return ("end", key, start, pcm)
    return ("audio", key, start, pcm) if pcm is not None else None


def standardize(frames, settings):
    """LAM-A2E opens the mouth with mouthLowerDown / mouthShrugUpper (its ARKit set is fitted to
    FLAME) and hardly moves jawOpen; standard ARKit heads and servos open the jaw. Move part of it."""
    out = frames.copy()
    lower = (frames[:, INDEX["mouthLowerDownLeft"]] + frames[:, INDEX["mouthLowerDownRight"]]) / 2
    shrug = frames[:, INDEX["mouthShrugUpper"]]
    out[:, INDEX["jawOpen"]] = (frames[:, INDEX["jawOpen"]] + settings["jaw_from_lower_down"] * lower
                                + settings["jaw_from_shrug_upper"] * shrug)
    for name in ("mouthLowerDownLeft", "mouthLowerDownRight"):
        out[:, INDEX[name]] *= settings["lower_down"]
    out[:, INDEX["mouthShrugUpper"]] *= settings["shrug_upper"]
    for name in ("mouthUpperUpLeft", "mouthUpperUpRight"):
        out[:, INDEX[name]] *= settings["upper_up"]
    return np.clip(out, 0.0, 1.0)


def encode_frames(frames):
    return base64.b64encode(np.round(np.clip(frames, 0, 1) * 255).astype(np.uint8).tobytes()).decode("ascii")


class Stream:
    """One reply of one robot: the audio not yet turned into frames, from `next_sample` on."""

    def __init__(self, key, start, now):
        self.key = key
        self.next_sample = start
        self.pending = np.zeros(0, np.float32)
        self.arrivals = deque(maxlen=256)  # (received up to sample, monotonic time)
        self.final = False
        self.final_at = None
        self.closed = False  # stopped, replaced or every frame sent
        self.stopped = False  # the speaker can still be playing after inference finished
        self.busy = False
        self.state = None
        self.anchor = start  # the sample the engine's state started at
        self.seq = 0
        self.started_at = now
        self.audio = 0
        self.first_signal = None  # absolute sample; some TTS replies begin with over a second of zeros
        self.semantic_emotion = None
        self.semantic_sounds = ()
        self.segment_id = None
        self.frames = 0
        self.first_latency_ms = None
        self.infer_ms = []

    @property
    def received(self):
        return self.next_sample + len(self.pending)

    def add(self, start, pcm, now):
        """Appends PCM at its sample position; returns how many samples were dropped (backlog)."""
        if start > self.received:
            self.pending = np.concatenate([self.pending, np.zeros(start - self.received, np.float32)])
        offset = self.received - start
        if offset < len(pcm):
            if self.first_signal is None:
                # Ignore digital padding and tiny encoding noise only. Never trim the audio.
                above = np.abs(pcm[offset:]) > 16 / 32768
                if above.any():
                    self.first_signal = self.received + int(above.argmax())
            self.pending = np.concatenate([self.pending, pcm[offset:]])
            self.audio += len(pcm) - offset
            self.arrivals.append((self.received, now))
        dropped = max(0, len(self.pending) - MAX_PENDING)
        if dropped:
            self.pending = self.pending[dropped:]
            self.next_sample += dropped
            self.state = None
        return dropped

    def ready_at(self, sample):
        return next((t for end, t in self.arrivals if end >= sample), None)


class FaceService:
    def __init__(self, config, engine_factory=None, clock=time.monotonic):
        self.config = config
        self.engine_name = config["engine"]
        self.engine_factory = engine_factory or (
            lambda: (A2fEngine if self.engine_name == "a2f" else LamEngine)(config))
        self.clock = clock
        self.engine = None
        self.status, self.reason = "loading", None
        self.robots = {r["room"]: r for r in config["robots"]}
        self.tracks = {room: i for i, room in enumerate(self.robots)}
        self.streams = {}
        self.tts_connected = dict.fromkeys(self.robots, False)
        self.publishers = {}
        self.wake = asyncio.Event()
        self._turn = 0
        self._background = set()
        self.started_streams = 0
        self.chunks = 0
        self.dropped = 0
        self.errors = 0
        self.last_latency_ms = None
        self.last_infer_ms = None
        chunk = config["chunk"]
        self.chunk_min, self.chunk_max = samples(chunk["min_s"]), samples(chunk["max_s"])
        self.lookahead = samples(chunk["lookahead_s"])

    # ---- reb_tts -> streams -------------------------------------------------------------
    def on_tts(self, room, message, now=None):
        """Returns the messages to publish (face_stop) for this TTS message."""
        event = tts_event(message)
        if event is None:
            return []
        now = self.clock() if now is None else now
        kind, key, start, pcm = event
        stream = self.streams.get(room)
        out = []
        if kind in ("stop", "clear"):
            if stream and not stream.stopped and (key is None or key == stream.key):
                out.append(self.close(room, stream, "stop" if kind == "stop" else "clear", start))
            return out
        if stream is None or stream.key != key:
            if pcm is None:  # the end marker of an older reply
                return out
            if stream and not stream.closed:
                out.append(self.close(room, stream, "replaced", None))
            stream = self.streams[room] = Stream(key, start, now)
            self.started_streams += 1
        elif pcm is not None and start is not None and start - stream.received > MAX_GAP:
            out.append(self.close(room, stream, "replaced", None))
            stream = self.streams[room] = Stream(key, start, now)
            self.started_streams += 1
        if stream.closed:
            return out
        data = message.get("data") if isinstance(message.get("data"), dict) else {}
        segment_id = data.get("turn_id") if isinstance(data.get("turn_id"), str) and data.get("turn_id") else None
        sem_emotion, sem_sounds = tts_semantic(message)
        if segment_id is not None and stream.segment_id is not None and segment_id != stream.segment_id:
            # Mixed-TTS moved to a new sentence segment: replace stale emotion / sound tags cleanly.
            stream.semantic_emotion = sem_emotion
            stream.semantic_sounds = sem_sounds
        else:
            if sem_emotion is not None:
                stream.semantic_emotion = sem_emotion
            if sem_sounds:
                stream.semantic_sounds = sem_sounds
        if segment_id is not None:
            stream.segment_id = segment_id
        if pcm is not None:
            dropped = stream.add(start, pcm, now)
            if dropped:
                self.dropped += dropped
                log.warning("backlog robot=%s dropped_s=%.1f", self.robots[room]["robot_id"], dropped / TTS_RATE)
        if kind == "end" and not stream.final:
            stream.final, stream.final_at = True, now
        self.wake.set()
        return out

    def close(self, room, stream, reason, at_sample):
        stream.stopped = True
        if not stream.closed:
            self.summary(room, stream, reason)
        stream.closed = True
        message = {"type": "face_stop", "robot_id": self.robots[room]["robot_id"],
                   "conversation_id": stream.key[0], "stream_epoch": stream.key[1], "reason": reason}
        if at_sample is not None:
            message["at_sample"] = at_sample
        return message

    def summary(self, room, stream, reason):
        infer = stream.infer_ms
        log.info("face robot=%s conv=%s epoch=%s end=%s audio_s=%.1f chunks=%d frames=%d "
                 "first_latency_ms=%s infer_ms_avg=%s infer_ms_max=%s", self.robots[room]["robot_id"],
                 stream.key[0][:12], stream.key[1], reason, stream.audio / TTS_RATE, stream.seq,
                 stream.frames, stream.first_latency_ms, round(sum(infer) / len(infer)) if infer else None,
                 max(infer) if infer else None)

    # ---- streams -> jobs ----------------------------------------------------------------
    def next_job(self, now=None):
        """The next chunk to infer, round-robin over robots: (room, stream, start, audio, lookahead,
        last, ready_at); its audio leaves the stream at once."""
        rooms = list(self.streams)
        for offset in range(len(rooms)):
            room = rooms[(self._turn + offset) % len(rooms)]
            stream = self.streams[room]
            if stream.closed or stream.busy:
                continue
            available = len(stream.pending)
            if stream.final:  # down to an empty last chunk: a streaming engine still holds frames
                take = min(available, self.chunk_max)
            elif available >= self.chunk_min + self.lookahead:
                take = min(available - self.lookahead, self.chunk_max) // STEP * STEP
            else:
                continue
            audio = stream.pending[:take]
            look = stream.pending[take:take + self.lookahead]
            last = stream.final and take == available
            if last:  # the end of the reply: pad to whole frames, silence comes after it
                audio = np.pad(audio, (0, -len(audio) % STEP))
                look = np.zeros(self.lookahead, np.float32)
            else:
                look = look[:len(look) // HOP * HOP]
            start = stream.next_sample
            needed = start + take + (0 if last else len(look))
            ready = stream.ready_at(needed) or (self.clock() if now is None else now)
            if last and stream.final_at is not None:  # it could not go before the end marker came
                ready = max(ready, stream.final_at)
            stream.pending = stream.pending[take:]
            stream.next_sample += take
            self._turn = (self._turn + offset + 1) % max(1, len(rooms))
            return room, stream, start, audio, look, last, ready
        return None

    def frames_message(self, room, stream, start, frames, last, latency_ms, infer_ms,
                       semantic_emotion=None, semantic_sounds=None):
        message = {"type": "face_frames", "robot_id": self.robots[room]["robot_id"],
                   "conversation_id": stream.key[0], "stream_epoch": stream.key[1], "seq": stream.seq,
                   "start_sample": start, "sample_rate": TTS_RATE, "fps": FPS, "frame_count": len(frames),
                   "layout": "arkit52", "encoding": "u8", "final": last,
                   "latency_ms": latency_ms, "infer_ms": infer_ms, "engine": self.engine_name}
        if getattr(self.engine, "with_emotion", False):
            # Audio2Emotion can read long digital silence as sadness. Stay neutral there, keeping
            # two frames for natural anticipatory mouth movement. The PCM clock never moves.
            onset = stream.first_signal
            quiet = len(frames) if onset is None else min(len(frames), max(0, (onset - start) // HOP - 2))
            if quiet:
                frames = frames.copy()
                frames[:quiet] = 0
            if quiet < len(frames):
                message.update(self.engine.emotion_fields(self.tracks[room], start - stream.anchor, len(frames), quiet))
        em = stream.semantic_emotion if semantic_emotion is None else semantic_emotion
        snd = stream.semantic_sounds if semantic_sounds is None else semantic_sounds
        if em:
            message["semantic_emotion"] = em
        if snd:
            message["semantic_sound"] = list(snd)
        # Optional preview data, never folded into the raw ARKit / hardware stream.
        cues = stream.state.get("lip_frame") if isinstance(stream.state, dict) else None
        if cues is not None and len(cues) == len(frames):
            message["lip_jrc_u8"] = encode_frames(cues)
        message["weights"] = encode_frames(frames)
        return message

    def finish(self, job, frames, state, infer_ms, now=None, offset=None,
               semantic_emotion=None, semantic_sounds=None):
        """The message for a finished job, or None if its stream was stopped meanwhile (or, with a
        streaming engine, no frame is ready yet). `offset`: where the frames start, in samples after
        the stream's anchor; a streaming engine answers with the frames it has, not the chunk's."""
        room, stream, start, _audio, _look, last, ready = job
        stream.busy = False
        if stream.closed or self.streams.get(room) is not stream:
            return None
        now = self.clock() if now is None else now
        stream.state = state
        if offset is not None:
            start = stream.anchor + offset
        if not len(frames):
            if last:
                stream.closed = True
                self.summary(room, stream, "final")
            return None
        stream.seq += 1
        stream.frames += len(frames)
        stream.infer_ms.append(infer_ms)
        latency = round((now - ready) * 1000)
        if stream.first_latency_ms is None:
            stream.first_latency_ms = round((now - stream.started_at) * 1000)
        self.chunks += 1
        self.last_latency_ms, self.last_infer_ms = latency, infer_ms
        message = self.frames_message(room, stream, start, frames, last, latency, infer_ms,
                                      semantic_emotion=semantic_emotion, semantic_sounds=semantic_sounds)
        if last:
            stream.closed = True
            self.summary(room, stream, "final")
        return message

    async def work(self):
        loop = asyncio.get_running_loop()
        try:
            self.engine = await loop.run_in_executor(None, self.engine_factory)
            self.status = "ready"
        except Exception as exc:
            self.status, self.reason = "error", f"模型加载失败：{type(exc).__name__}: {exc}"[:200]
            log.exception("model load failed")
            return
        while True:
            job = self.next_job()
            if job is None:
                self.wake.clear()
                await self.wake.wait()
                continue
            room, stream = job[0], job[1]
            stream.busy = True
            if stream.state is None:
                stream.anchor = job[2]
            job_emotion = stream.semantic_emotion
            job_sounds = stream.semantic_sounds
            streaming = getattr(self.engine, "streaming", False)
            if streaming and getattr(self.engine, "accepts_semantic", False):
                call = functools.partial(self.engine.infer, job[3], job[4], stream.state, last=job[5],
                                         track=self.tracks[room], semantic_emotion=job_emotion,
                                         semantic_sounds=job_sounds)
            elif streaming:
                call = functools.partial(self.engine.infer, job[3], job[4], stream.state, last=job[5],
                                         track=self.tracks[room])
            else:
                call = functools.partial(self.engine.infer, job[3], job[4], stream.state)
            started = time.perf_counter()
            try:
                if streaming or len(job[3]):
                    frames, state, *offset = await loop.run_in_executor(None, call)
                else:  # the end came after the last chunk: nothing left to infer
                    frames, state, offset = np.zeros((0, len(ARKIT_NAMES)), np.float32), stream.state, []
            except Exception as exc:
                stream.busy = False
                stream.state = None
                self.errors += 1
                log.warning("infer failed robot=%s error=%s", self.robots[room]["robot_id"], exc)
                continue
            message = self.finish(job, frames, state, round((time.perf_counter() - started) * 1000),
                                  offset=offset[0] if offset else None,
                                  semantic_emotion=job_emotion or "", semantic_sounds=job_sounds)
            if message:
                await self.publish(room, message)
            self.wake.set()

    # ---- Room I/O -----------------------------------------------------------------------
    def url(self, room, channel):
        return f"{self.config['room_root']}/{room}/{channel}"

    async def connect(self, room, channel):
        import websockets

        options = dict(open_timeout=5, ping_interval=20, max_size=None)
        try:
            # the Room is on the LAN: never through a system proxy (websockets >= 15)
            ws = await websockets.connect(self.url(room, channel), proxy=None, **options)
        except TypeError:  # an older websockets has no proxy argument
            ws = await websockets.connect(self.url(room, channel), **options)
        welcome = json.loads(await asyncio.wait_for(ws.recv(), 5))
        if welcome.get("type") != "WELCOME" or welcome.get("ok") is not True:
            await ws.close()
            raise ValueError(f"{room}/{channel} 没有返回 WELCOME")
        if welcome.get("room") != room or welcome.get("robotId") != channel:
            await ws.close()
            raise ValueError(f"WELCOME 不匹配：期望 {room}/{channel}，"
                             f"收到 {welcome.get('room')}/{welcome.get('robotId')}")
        return ws

    async def watch_tts(self, robot):
        """Her TTS on reb_tts, read only."""
        room, backoff = robot["room"], 1.0
        while True:
            try:
                ws = await self.connect(room, self.config.get("tts_channel", "reb_tts"))
                await ws.send(SUBSCRIBE)
                self.tts_connected[room], backoff = True, 1.0
                log.info("tts connected robot=%s room=%s", robot["robot_id"], room)
                async for raw in ws:
                    if not isinstance(raw, str):
                        continue
                    try:
                        message = json.loads(raw)
                    except ValueError:
                        continue
                    for out in self.on_tts(room, message):
                        await self.publish(room, out)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("tts disconnected robot=%s room=%s error=%s retry=%.0fs",
                            robot["robot_id"], room, exc, backoff)
            self.tts_connected[room] = False
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 15)

    async def drain(self, room, ws):
        """The Room also pushes everything on reb_sam to this publisher; read and drop it. A socket
        nobody reads stops answering keepalive pings once its queue is full."""
        try:
            async for _ in ws:
                pass
        except Exception:
            pass
        finally:
            if self.publishers.get(room) is ws:
                self.publishers.pop(room, None)

    async def publish(self, room, message):
        for attempt in range(2):
            try:
                if room not in self.publishers:
                    ws = await self.connect(room, self.config["publish_channel"])
                    self.publishers[room] = ws
                    task = asyncio.create_task(self.drain(room, ws))
                    self._background.add(task)
                    task.add_done_callback(self._background.discard)
                await self.publishers[room].send(json.dumps(message, ensure_ascii=False,
                                                            separators=(",", ":")))
                return
            except Exception as exc:
                stale = self.publishers.pop(room, None)
                if stale is not None:
                    try:
                        await stale.close()
                    except Exception:
                        pass
                if attempt:
                    log.warning("publish failed room=%s error=%s", room, exc)

    def health_message(self, room):
        backlog = sum(len(s.pending) for s in self.streams.values() if not s.closed) / TTS_RATE
        return {"type": "face_health", "robot_id": self.robots[room]["robot_id"], "status": self.status,
                "reason": self.reason, "tts_connected": self.tts_connected[room], "engine": self.engine_name,
                "device": getattr(self.engine, "device", None),
                "lip_cues": bool(getattr(self.engine, "lip_factory", None)),
                "a2e": bool(getattr(self.engine, "with_emotion", False)), "fps": FPS, "layout": "arkit52",
                "names": list(ARKIT_NAMES), "streams": self.started_streams, "chunks": self.chunks,
                "backlog_s": round(backlog, 2), "dropped_s": round(self.dropped / TTS_RATE, 2),
                "errors": self.errors, "last_latency_ms": self.last_latency_ms,
                "last_infer_ms": self.last_infer_ms}

    async def health(self):
        beats = 0
        while True:
            await asyncio.gather(*(self.publish(room, self.health_message(room)) for room in self.robots))
            beats += 1
            if beats % 30 == 1:
                log.info("stats status=%s device=%s tts=%s streams=%d chunks=%d dropped_s=%.1f errors=%d "
                         "last_latency_ms=%s last_infer_ms=%s", self.status,
                         getattr(self.engine, "device", None),
                         {self.robots[r]["robot_id"]: c for r, c in self.tts_connected.items()},
                         self.started_streams, self.chunks, self.dropped / TTS_RATE, self.errors,
                         self.last_latency_ms, self.last_infer_ms)
            await asyncio.sleep(float(self.config.get("health_interval_s", 2)))

    async def run(self):
        tasks = [asyncio.create_task(self.work()), asyncio.create_task(self.health())]
        tasks += [asyncio.create_task(self.watch_tts(robot)) for robot in self.config["robots"]]
        await asyncio.gather(*tasks)


def _lowpass(up=2, down=3, half=10):
    """The anti-aliasing filter scipy.signal.resample_poly would use (Kaiser-windowed sinc, beta 5)."""
    taps = 2 * half * max(up, down) + 1
    t = np.arange(taps) - (taps - 1) / 2
    cutoff = 1 / max(up, down)
    h = np.sinc(cutoff * t) * np.kaiser(taps, 5.0)
    return (h / h.sum() * up).astype(np.float32)


LOWPASS = _lowpass()


def resample_24k_to_16k(audio):
    """Polyphase 2:3, zero phase: output j sits on input sample 1.5 j."""
    up = np.zeros(len(audio) * 2, np.float32)
    up[::2] = audio
    return np.convolve(up, LOWPASS, mode="same")[::3].astype(np.float32)


class Resampler:
    """24 kHz -> 16 kHz for one continuous stream, chunk by chunk without seams: each step filters with
    `CONTEXT` real samples on both sides and keeps the last `CONTEXT` back until more audio (or the end)."""

    CONTEXT = 120  # input samples; the filter reaches 15 of them on each side

    def __init__(self):
        self.buffer = np.zeros(self.CONTEXT, np.float32)  # silence before the start
        self.done = self.CONTEXT  # buffer index of the first input sample not yet resampled

    def push(self, audio, last=False):
        self.buffer = np.concatenate([self.buffer, np.asarray(audio, np.float32)])
        if last:
            self.buffer = np.concatenate([self.buffer, np.zeros(-(len(self.buffer) - self.done) % 3
                                                                + self.CONTEXT, np.float32)])
            end = len(self.buffer) - self.CONTEXT
        else:
            end = self.done + (len(self.buffer) - self.CONTEXT - self.done) // 3 * 3
        if end <= self.done:
            return np.zeros(0, np.float32)
        segment = self.buffer[self.done - self.CONTEXT:end + self.CONTEXT]
        out = resample_24k_to_16k(segment)
        skip = self.CONTEXT * 2 // 3
        out = out[skip:skip + (end - self.done) * 2 // 3]
        self.buffer = self.buffer[end - self.CONTEXT:]
        self.done = self.CONTEXT
        return out


class A2fEngine:
    """NVIDIA Audio2Face-3D (SDK: MIT; Claire v2.3.1: NVIDIA Open Model License) through a2f-bridge.exe,
    which install_a2f_win.ps1 builds. A frame needs the audio up to 0.26 s after it, so a chunk's last
    frames come with the next chunk (or the end); each robot's replies run on its own track."""

    streaming = True
    accepts_semantic = True

    def __init__(self, config):
        paths = json.loads((HERE / "a2f" / "paths.json").read_text(encoding="utf-8-sig"))
        self.bridge, self.model = paths["bridge"], paths["model"]
        if config["a2f"].get("model"):  # another model.json next to the downloaded one (e.g. a tuned solve)
            self.model = str(Path(self.model).parent / config["a2f"]["model"])
        a2e = config["a2f"]["a2e"]
        self.a2e = paths.get("a2e") if a2e["enabled"] else None
        if a2e["enabled"] and not self.a2e:
            log.warning("a2f.a2e is on but Audio2Emotion is not installed (install_a2f_win.ps1); emotion stays fixed")
        self.a2e_args = [f"a2e={self.a2e}", f"a2e_window={int(float(a2e['window_s']) * A2F_RATE)}",
                         f"a2e_skip={int(a2e['skip'])}",
                         f"a2e_semantic_blend={float(a2e.get('semantic_blend', 0.68)):.2f}"] if self.a2e else []
        self.heard = {}  # track -> recent (16 kHz timestamp, emotion vector) pairs
        self.env = dict(os.environ, PATH=os.pathsep.join([*paths["path"], os.environ.get("PATH", "")]))
        self.tracks = len(config["robots"])
        emotion = config["a2f"].get("emotion", {})
        self.base_emotion = np.array([float(emotion.get(name, 0)) for name in EMOTIONS], np.float32)
        poses = np.load(Path(self.model).parent / "bs_skin.npz")["poseNames"]
        poses = [p.decode() if isinstance(p, bytes) else str(p) for p in poses]
        poses = [p for p in poses if p != "neutral"]
        missing = set(ARKIT_NAMES) - set(poses)
        if missing:
            raise ValueError(f"模型的表情基缺少 {sorted(missing)}")
        self.order = np.array([poses.index(name) for name in ARKIT_NAMES])
        self.settings = config["a2f"]
        self.device = "cuda"
        self.proc = None
        self.generation = 0
        self.track_emotions = {}
        self.lip_factory = None
        if self.settings.get("lip_cues", True) and (HERE / "models/lipsync_student_streaming_fp32.onnx").is_file():
            try:
                from diction import load_model
                self.lip_factory = load_model()
            except Exception:
                log.exception("lip cues unavailable; continuing with A2F")
        started = time.perf_counter()
        self.start()
        # The first inference builds CUDA state: do it now, not on her first reply.
        state = None
        for _ in range(3):
            _frames, state, _offset = self.infer(np.zeros(STEP, np.float32), None, state, track=0)
        self.infer(np.zeros(0, np.float32), None, state, last=True, track=0)
        log.info("model loaded engine=a2f model=%s weights=%d a2e=%s load_s=%.1f", Path(self.model).parent.name,
                 len(poses), self.with_emotion, time.perf_counter() - started)

    def start(self):
        if self.proc is not None:
            self.proc.kill()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen([self.bridge, f"model={self.model}", f"tracks={self.tracks}", f"fps={FPS}",
                                      *self.a2e_args],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     cwd=str(Path(self.bridge).parent), env=self.env, creationflags=flags)
        threading.Thread(target=self._stderr, args=(self.proc,), daemon=True).start()
        self.generation += 1
        kind, payload = self._read()
        if kind != b"H":
            raise RuntimeError(f"a2f-bridge 启动失败：{payload}")
        header = json.loads(payload)
        if header["weights"] != len(self.order) or header["sample_rate"] != A2F_RATE:
            raise RuntimeError(f"a2f-bridge 的输出不是 52 个表情基 / 16 kHz：{header}")
        self.with_emotion = bool(header.get("a2e"))
        self.track_emotions = {}
        for track in range(self.tracks):
            self._send(b"M", track, self.base_emotion)
            self._until(b"K", track)
            self.track_emotions[track] = self.base_emotion.copy()

    @staticmethod
    def _stderr(proc):
        for line in proc.stderr:
            text = line.decode("utf-8", "replace").rstrip()
            if text:
                log.warning("a2f-bridge: %s", text)

    def _exact(self, size):
        data = self.proc.stdout.read(size)
        if len(data) != size:
            raise RuntimeError(f"a2f-bridge 退出了（退出码 {self.proc.poll()}）")
        return data

    def _read(self):
        """(kind, payload): payload is text for H/X, (track, timestamp, values) for F/S, track for K,
        (track, frames) for D."""
        kind = self._exact(1)
        if kind in (b"H", b"X"):
            (size,) = struct.unpack("<I", self._exact(4))
            return kind, self._exact(size).decode("utf-8", "replace")
        if kind in (b"F", b"S"):
            track, timestamp, count = struct.unpack("<IqI", self._exact(16))
            return kind, (track, timestamp, np.frombuffer(self._exact(count * 4), "<f4"))
        if kind == b"K":
            return kind, struct.unpack("<I", self._exact(4))[0]
        if kind == b"D":
            return kind, struct.unpack("<IQ", self._exact(12))
        raise RuntimeError(f"a2f-bridge 发来了不认识的消息 {kind!r}")

    def _send(self, kind, track, values=None):
        message = kind + struct.pack("<I", track)
        if values is not None:
            values = np.ascontiguousarray(values, "<f4")
            message += struct.pack("<I", len(values)) + values.tobytes()
        self.proc.stdin.write(message)
        self.proc.stdin.flush()

    def _until(self, kind, track, frames=None):
        """Reads up to the answer `kind` for `track`; frames on the way go into `frames`."""
        while True:
            got, payload = self._read()
            if got == b"X":
                raise RuntimeError(f"a2f-bridge: {payload}")
            if got == b"S":
                self.heard.setdefault(payload[0], deque(maxlen=32)).append((payload[1], payload[2].copy()))
            elif got == b"F" and frames is not None and payload[0] == track:
                frames.append(payload)
            elif got == kind and (payload if got == b"K" else payload[0]) == track:
                return payload

    def emotion(self, track, timestamp=None):
        """The latest reported emotion at this 16 kHz time, never a later one."""
        values = next((v for t, v in reversed(self.heard.get(track, ())) if timestamp is None or t <= timestamp), None)
        if values is None:
            return None
        top = sorted(((float(v), name) for v, name in zip(values, EMOTIONS) if v >= 0.1), reverse=True)[:3]
        return {name: round(v, 2) for v, name in top}

    def emotion_fields(self, track, offset, count, quiet=0):
        """Start each block independently, with any later changes indexed by face frame."""
        first = offset * A2F_RATE // TTS_RATE
        current = self.emotion(track, first + quiet * A2F_RATE // FPS)
        fields = {}
        if current:
            if quiet:
                fields["emotion_changes"] = [[quiet, current]]
            else:
                fields["emotion"] = current
        for timestamp, _ in self.heard.get(track, ()):
            frame = ((timestamp - first) * FPS + A2F_RATE - 1) // A2F_RATE
            if quiet < frame < count:
                value = self.emotion(track, timestamp)
                if value != current:
                    fields.setdefault("emotion_changes", []).append([frame, value])
                    current = value
        return fields

    def infer(self, audio, lookahead, state, last=False, track=0, semantic_emotion=None, semantic_sounds=()):
        """Pushes the chunk (24 kHz) and returns (frames, state, offset): the frames ready now, in our
        layout, and where they start, in 24 kHz samples after the first chunk of this state."""
        if self.proc is None or self.proc.poll() is not None:
            log.warning("a2f-bridge restarting (exit code %s)", self.proc and self.proc.poll())
            self.start()
        base = getattr(self, "base_emotion", np.zeros(len(EMOTIONS), np.float32))
        target_emotion = semantic_emotion_vector(semantic_emotion, semantic_sounds, base)
        prev_emotion = getattr(self, "track_emotions", {}).get(track, base)
        if state is None or state["generation"] != self.generation:
            if not np.allclose(target_emotion, prev_emotion):
                self._send(b"M", track, target_emotion)
                self._until(b"K", track)
                if not hasattr(self, "track_emotions"):
                    self.track_emotions = {}
                self.track_emotions[track] = target_emotion.copy()
            self._send(b"R", track)
            self._until(b"K", track)
            self.heard.pop(track, None)
            state = {"generation": self.generation, "resampler": Resampler(), "next": 0}
        elif not np.allclose(target_emotion, prev_emotion):
            self._send(b"M", track, target_emotion)
            self._until(b"K", track)
            if not hasattr(self, "track_emotions"):
                self.track_emotions = {}
            self.track_emotions[track] = target_emotion.copy()
        pcm = state["resampler"].push(audio, last)
        got = []
        if len(pcm):
            self._send(b"A", track, pcm)
            self._until(b"K", track, got)
        if last:
            self._send(b"E", track)
            self._until(b"D", track, got)
        first = state["next"]
        rows = {}
        for _track, timestamp, weights in got:
            index = int(round(timestamp * FPS / A2F_RATE))
            if index >= first:
                rows[index] = weights
        state["lip_frame"] = None
        if getattr(self, "lip_factory", None):
            try:
                if "lips" not in state:
                    state["lips"] = self.lip_factory()
                state["lips"].push(pcm, last)
                if rows:
                    state["lip_frame"] = state["lips"].sample(first, max(rows) + 1 - first)
            except Exception:
                self.lip_factory = None
                log.exception("lip cues disabled after inference error; continuing with A2F")
        if not rows:
            return np.zeros((0, len(ARKIT_NAMES)), np.float32), state, first * HOP
        frames, previous = [], rows.get(first)
        for index in range(first, max(rows) + 1):
            previous = rows.get(index, previous)
            frames.append(previous if previous is not None else np.zeros(len(self.order), np.float32))
        state["next"] = max(rows) + 1
        out = a2f_mapping(np.asarray(frames, np.float32)[:, self.order], self.settings,
                          semantic_emotion=semantic_emotion)
        return out.astype(np.float32), state, first * HOP


class LamEngine:
    """LAM-A2E (vendor/lam_a2e, Apache-2.0) on the GPU when there is one."""

    def __init__(self, config):
        sys.path.insert(0, str(HERE / "vendor"))
        import torch
        from lam_a2e import StreamingAudio2Expression

        settings = config["lam"]
        wanted = settings.get("device", "auto")
        self.device = ("cuda" if torch.cuda.is_available() else "cpu") if wanted == "auto" else wanted
        started = time.perf_counter()
        self.model = StreamingAudio2Expression(
            HERE / settings["model_path"], HERE / "vendor" / "lam_a2e" / "wav2vec2_config.json",
            device=self.device, identity=int(settings.get("identity", 0)),
            blinks=bool(settings.get("blinks", True)))
        self.retarget = settings["retarget"]
        # The first CUDA call compiles kernels: do it now, not on her first reply.
        self.model.infer(np.zeros(STEP * 3, np.float32), np.zeros(0, np.float32), TTS_RATE,
                         self.model.new_state())
        log.info("model loaded device=%s load_s=%.1f", self.device, time.perf_counter() - started)

    def infer(self, audio, lookahead, state):
        frames, state = self.model.infer(audio, lookahead, TTS_RATE, state or self.model.new_state())
        return standardize(frames, self.retarget), state


def main():
    (HERE / "logs").mkdir(exist_ok=True)
    handlers = [logging.StreamHandler(sys.stdout),
                RotatingFileHandler(HERE / "logs" / "face.log", maxBytes=5_000_000,
                                    backupCount=3, encoding="utf-8")]
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(message)s")
    guard = socket.socket()
    try:
        guard.bind(("127.0.0.1", SINGLETON_PORT))
    except OSError:
        log.error("已有一个表情服务在运行（端口 %d 被占用），不重复启动。", SINGLETON_PORT)
        sys.exit(2)
    config = load_config()
    log.info("start rooms=%s root=%s", [(r["robot_id"], r["room"]) for r in config["robots"]],
             config["room_root"])
    try:
        asyncio.run(FaceService(config).run())
    except KeyboardInterrupt:
        log.info("stopped")


if __name__ == "__main__":
    main()
