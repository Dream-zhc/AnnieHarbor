"""Bounded per-robot event facts and conservative, explicit speak policy.

This module has no Room, Realtime, HTTP or LangGraph dependency.
"""

from collections import OrderedDict, deque
from dataclasses import dataclass, field

from annie_core import NormalizedEvent

# Embedded repeats a held press about once a second. Same rule as V1: reply
# to the first report, again only after level 0 or a quiet gap. A lingering
# smell is re-reported every 1-5 s (10-22 board log), so gas waits longer.
SENSOR_REARM_GAP_MS = 3_000
GAS_REARM_GAP_MS = 10_000
# Embedded body parts (V1 protocol): 1额头/2鼻子/3脸颊/4肩膀拍打.
BODY_PARTS = {1: "额头", 2: "鼻子", 3: "脸颊", 4: "肩膀"}
HEAD_IDS = {"head", "head_touch", "head-top", "top_head", "头顶", "摸头"}
PRESS_WORDS = {1: "轻轻碰了", 2: "轻轻按了", 3: "按了", 4: "重重按了", 5: "很用力按了"}
PAT_WORDS = {1: "轻轻拍了", 2: "拍了", 3: "拍了", 4: "重重拍了", 5: "很用力拍了"}
# Persona first: the 10-22 replies were a bare interjection plus a restatement
# of the stimulus, identical across personas. No example lines here: the model
# copies them verbatim (see config/personas.toml). 11-02: “可以顺着正在进行的话题”
# pulled four touches in a row back to an old topic, so an event is answered on its own.
# 12-07: the list of don'ts above (“不要用‘某处被碰了’这类被动句”) was in every prompt and the
# demo still said “额头被轻轻碰了一下，感觉好温柔呀” six times in two minutes. Each event now
# says whose it is and what she may say to the person, instead of what not to say.
_MINE = "这不是谁说的话，是发生在你身上的事；这一轮没有人开口，没有原话可接，也不是要你照念的台词。"
_SAY = (
    "开口就冲着面前的人说，第一句说的是TA或你想要的，发生了什么留在心里不复述，不说某处被碰或被拍了、不添冷暖软硬；"
    "只回应这件事本身，不借机拉回之前的话题。"
    "一两句口语，按你当前的性格和此刻的心情来；只说出口的话，不写动作、神态或心理过程，"
    "不提传感器或数字，不执行物理动作。"
)


def touch_phrase(payload: dict) -> tuple[str | None, str]:
    """(body part or None, "轻轻按了你的额头") for a touch/pressure report."""
    sensor_id, name = payload.get("id"), payload.get("name")
    part = BODY_PARTS.get(sensor_id) if type(sensor_id) is int else None
    if part is None and str(sensor_id or "").lower() in HEAD_IDS:
        part = "头顶"
    if part is None and isinstance(name, str):
        part = next((item for item in (*BODY_PARTS.values(), "头顶") if item in name), None)
    words = PAT_WORDS if part == "肩膀" else PRESS_WORDS
    action = words.get(payload.get("level"), "碰了")
    return part, f"{action}你的{part}" if part else f"{action}你一下"


def _body_prompt(payload: dict) -> str:
    _part, touched = touch_phrase(payload)
    return (
        f"现场情况：有人{touched}。" + _MINE
        + "对碰你的人说你的反应：喜欢还是嫌烦，想让TA继续、轻点、换个地方还是住手，"
        "或者问TA想干什么、跟TA提个条件，选最像你的一种。" + _SAY
    )


GAS_PROMPT = (
    "现场情况：你突然闻到一股气味，有点刺鼻呛人、隐约像打火机或燃气那样怪怪的味儿，分不清具体是什么、从哪飘来的。" + _MINE
    + "说你闻到之后的反应：皱眉嫌弃、有点警觉或好奇，问面前的人是不是点着什么了或者怎么一股呛人的怪味；"
    "不往吃的或香味上猜，也不说得很吓人、不一口咬定危不危险。" + _SAY
)
RADAR_PROMPT = (
    "现场情况：有人凑到你跟前，离得很近。" + _MINE
    + "说你的反应：被吓一跳、好奇TA想看什么、让TA退后一点或看个仔细，选最像你的一种。" + _SAY
)
BRIEF_AGAIN = "这是这一会儿里的第二回了：换个不一样的开头，只用几个字陈述或感叹应一下，不反问，像人被连着碰时那样带点不耐烦或无奈。"
# 12-08 demo: shoulder, shoulder, forehead, cheek in 35 s; every spot was new, so each got
# a quip, four of them “是想……吗？”. Each spot still gets its reply (11-19: a guide shows
# the spots one by one); from the third touch anywhere within a minute she is told so, to
# answer the run of touches rather than guess again.
BURST_WINDOW_MS = 60_000
BURST_FROM = 3
BURST_NOTE = ("这一分钟里你已经被碰了{n}次（{parts}），这次又来："
              "直接说说你对被这样一处接一处地碰是什么态度，换一种和刚才不一样的说法，别再猜TA想干什么，不用问句收尾。")
STRONG_LEVEL = 4


@dataclass
class EventPolicy:
    facts: OrderedDict = field(default_factory=OrderedDict)
    seen: OrderedDict = field(default_factory=OrderedDict)
    cooldown: dict = field(default_factory=dict)
    held: dict = field(default_factory=dict)
    history: deque = field(default_factory=lambda: deque(maxlen=80))
    # One greeting per recognised person in this window (user decision 2026-10-16).
    greet_cooldown_ms: int = 30 * 60_000
    habituation: bool = False
    habit_quiet_ms: int = 120_000
    habit: dict = field(default_factory=dict)
    body_recent: deque = field(default_factory=lambda: deque(maxlen=16))
    _charges: OrderedDict = field(default_factory=OrderedDict)

    def snapshot(self, now_ms: int):
        self._prune(now_ms)
        return {"facts": list(self.facts.values()), "events": list(self.history)}

    def _prune(self, now_ms: int):
        for key in [key for key, value in self.facts.items()
                    if value["expires_at_ms"] <= now_ms]:
            self.facts.pop(key, None)
        for key in [key for key, expires in self.seen.items() if expires <= now_ms]:
            self.seen.pop(key, None)
        for key in [key for key, expires in self.cooldown.items() if expires <= now_ms]:
            self.cooldown.pop(key, None)
        for key in [key for key, expires in self.held.items() if expires <= now_ms]:
            self.held.pop(key, None)
        for key in [key for key, seen in self.habit.items()
                    if now_ms - seen["last_ms"] >= self.habit_quiet_ms]:
            self.habit.pop(key, None)

    def confirm_submitted(self, row: dict):
        self._charges.pop(id(row), None)

    def release_unsubmitted(self, row: dict):
        """Undo habituation / cooldown charges for a queued event that never spoke."""
        charge = self._charges.pop(id(row), None)
        if not charge:
            return
        habit_key = charge.get("habit_key")
        if habit_key is not None and habit_key in self.habit:
            seen = self.habit[habit_key]
            if seen["count"] <= 1:
                self.habit.pop(habit_key, None)
            else:
                seen["count"] -= 1
        body_entry = charge.get("body_entry")
        if body_entry is not None:
            try:
                self.body_recent.remove(body_entry)
            except ValueError:
                pass
        cooldown = charge.get("cooldown")
        if cooldown is not None:
            cooldown_key, cooldown_until = cooldown
            if self.cooldown.get(cooldown_key) == cooldown_until:
                self.cooldown.pop(cooldown_key, None)

    def _habituated(self, stimulus, now_ms, *, strong=False):
        """The first time "fresh", the next "brief", then "silent" until a quiet gap."""
        if not self.habituation:
            return "fresh"
        seen = self.habit.get(stimulus)
        count = seen["count"] + 1 if seen else 1
        self.habit[stimulus] = {"count": count, "last_ms": now_ms}
        return "fresh" if count == 1 else "brief" if count == 2 or strong else "silent"

    def _body_burst(self, part, now_ms):
        """Touches anywhere within a minute; "" below BURST_FROM or with habituation off."""
        if not self.habituation:
            return ""
        recent = self.body_recent
        recent.append((now_ms, part))
        while recent and now_ms - recent[0][0] > BURST_WINDOW_MS:
            recent.popleft()
        if len(recent) < BURST_FROM:
            return ""
        parts = "、".join(dict.fromkeys(spot for _at, spot in recent))
        return BURST_NOTE.format(n=len(recent), parts=parts)

    def route(self, event: NormalizedEvent, *, robot_id: str, transport: str,
              identity: dict, now_ms: int) -> dict:
        self._prune(now_ms)
        ttl = event.ttl_ms if event.ttl_ms is not None else 10_000
        when = event.ts_ms if event.ts_ms is not None else now_ms
        reason = None
        if not 1 <= ttl <= 60_000 or when > now_ms + 5_000 or when + ttl <= now_ms:
            reason = "stale_or_invalid_time"
        if event.confidence is not None and not 0 <= event.confidence <= 1:
            reason = "invalid_confidence"
        # The source inside a Room message is *claimed* metadata. Transport
        # attribution always comes from the independently verified Room socket.
        key = (event.kind, transport, str(event.payload.get("id", ""))[:64])
        event_key = (transport, event.event_id) if event.event_id else None
        if reason is None and event_key is not None and event_key in self.seen:
            reason = "duplicate_event_id"
        if reason is None and event_key is not None:
            self.seen[event_key] = when + ttl
            if len(self.seen) > 256:
                self.seen.popitem(last=False)

        decision = "dropped" if reason else "context_only"
        prompt = stimulus = None
        charge = {}
        if not reason and event.kind in {"sensor.touch", "sensor.pressure", "sensor.gas"}:
            # Touch/pressure 1-5 and gas 1 always get a reply (V1 behavior);
            # level 0 is a release that only updates context and re-arms.
            level = event.payload.get("level")
            level = level if type(level) is int and level > 0 else 0
            fresh = key not in self.held
            if level:
                self.held[key] = now_ms + (GAS_REARM_GAP_MS if event.kind == "sensor.gas"
                                           else SENSOR_REARM_GAP_MS)
            else:
                self.held.pop(key, None)
            if not level:
                reason = "context_only"
            elif not fresh:
                reason = "sensor_held"
            else:
                gas = event.kind == "sensor.gas"
                stimulus = "gas" if gas else "body"
                part = None if gas else (touch_phrase(event.payload)[0] or "身上")
                burst = "" if gas else self._body_burst(part, now_ms)
                habit_key = ("gas",) if gas else ("body", touch_phrase(event.payload)[0] or "")
                habit = self._habituated(
                    habit_key, now_ms,
                    strong=not gas and level >= STRONG_LEVEL)
                if habit == "silent":
                    decision, reason = "habituated", "habituated"
                else:
                    decision = "need_response"
                    prompt = ((GAS_PROMPT if gas else _body_prompt(event.payload))
                              + burst + (BRIEF_AGAIN if habit == "brief" else ""))
                    if self.habituation:
                        charge["habit_key"] = habit_key
                        if not gas:
                            charge["body_entry"] = (now_ms, part)
        elif not reason and event.kind == "sensor.radar":
            # Embedded already decided the person is too close. Reply once,
            # then ignore repeats until the cooldown so a held trigger cannot spam.
            if key in self.cooldown:
                decision, reason = "dropped", "cooldown"
            else:
                stimulus = "radar"
                habit = self._habituated(("radar",), now_ms)
                cooldown_until = now_ms + 15_000
                if habit == "silent":
                    decision, reason = "habituated", "habituated"
                else:
                    decision = "need_response"
                    prompt = RADAR_PROMPT + (BRIEF_AGAIN if habit == "brief" else "")
                    charge["cooldown"] = (key, cooldown_until)
                    if self.habituation:
                        charge["habit_key"] = ("radar",)
                self.cooldown[key] = cooldown_until
        elif not reason and event.kind == "vision.known_arrival":
            # A face the vision side recognised and the runtime saw arrive and
            # stay. Gestures (waving) stay context only, by user decision.
            name = str(event.payload.get("name") or "").strip()
            name = "".join(ch for ch in name if ch.isprintable() and ch not in "\r\n")[:24]
            greet_key = (event.kind, transport, name)
            if not name:
                reason = "context_only"
            elif greet_key in self.cooldown:
                decision, reason = "dropped", "cooldown"
            else:
                decision = "need_response"
                prompt = (
                    f"现场情况：你认出{name}刚来到你面前。这不是用户说的话，也不是要你照念的台词。"
                    "按你当前的性格，用一句很短、自然的话跟TA打招呼，可以叫名字。"
                    "话从你这边起头，说你看到TA的第一反应，不问TA最近怎么样。"
                    "不要提摄像头、识别或画面，不要复述这段说明，不要执行物理动作。"
                )
                cooldown_until = now_ms + self.greet_cooldown_ms
                self.cooldown[greet_key] = cooldown_until
                charge["cooldown"] = (greet_key, cooldown_until)
        elif not reason and event.kind == "vision.face_registered":
            # The person asked to be remembered and is waiting for the answer.
            name = str(event.payload.get("name") or "").strip()
            name = "".join(ch for ch in name if ch.isprintable() and ch not in "\r\n")[:24]
            state = event.payload.get("state")
            why = str(event.payload.get("reason") or "").strip()[:40]
            if not name or state not in {"completed", "failed"}:
                reason = "context_only"
            else:
                decision = "need_response"
                prompt = (
                    f"现场情况：你刚刚记住了{name}的脸，以后见面能认出TA。"
                    "这不是用户说的话，也不是要你照念的台词。按你当前的性格，"
                    "用一句很短、自然的话告诉TA你记住了，可以叫名字。"
                    if state == "completed" else
                    f"现场情况：刚才没能记住{name}的脸（{why or '没采到清楚的正脸'}）。"
                    "这不是用户说的话，也不是要你照念的台词。按你当前的性格，用一句很短的话"
                    "告诉TA没记住，请TA正对着你、离近一点，再跟你说一次。"
                ) + "不要提摄像头、样本、注册或系统，不要复述这段说明，不要执行物理动作。"
        elif not reason and event.kind == "inner.thought":
            # Her own wish to speak, composed by the runtime (annie_brain.inner_life).
            # A Room robot_event can carry any kind: only the internal transport counts.
            text = event.payload.get("prompt")
            if not transport.startswith("inner:") or not isinstance(text, str) or not text.strip():
                decision, reason = "dropped", "untrusted_inner_thought"
            else:
                decision, prompt = "need_response", text[:800]
        elif not reason and event.kind == "vision.emotion":
            # Facial emotion reaction composed by FaceEmotionService; internal transport only.
            text = event.payload.get("prompt")
            if not transport.startswith("face_emotion:") or not isinstance(text, str) or not text.strip():
                decision, reason = "dropped", "untrusted_face_emotion"
            else:
                decision, prompt = "need_response", text[:800]
        elif not reason:
            reason = "context_only"

        fact = {
            "kind": event.kind, "robot_id": robot_id, "transport": transport,
            "claimed_source": event.source, "confidence": event.confidence,
            "observed_ms": when, "expires_at_ms": when + ttl,
            # Never copy arbitrary image/frame/track payloads into the UI or
            # the Realtime history. Facts are deliberately small and typed.
            "summary": {
                "level": event.payload.get("level"),
                "sensor_id": str(event.payload.get("id", ""))[:64],
                "distance": event.payload.get("distance")
                if type(event.payload.get("distance")) in (int, float) else None,
                "tracks_count": len(event.payload.get("tracks", []))
                if isinstance(event.payload.get("tracks"), list) else None,
            },
        }
        if reason not in {"stale_or_invalid_time", "invalid_confidence", "duplicate_event_id"}:
            self.facts[key] = fact
            self.facts.move_to_end(key)
            if len(self.facts) > 64:
                self.facts.popitem(last=False)
        row = {
            **identity, "event_id": event.event_id, "kind": event.kind,
            "decision": decision, "reason": reason, "transport": transport,
            "observed_ms": when, "expires_at_ms": when + ttl,
            "prompt": prompt, "status": "observed", "summary": fact["summary"],
            "stimulus": stimulus,
            # After a greeting or a face result the person usually answers:
            # listen like after a reply.
            "listen_after": decision == "need_response" and event.kind in {
                "vision.known_arrival", "vision.face_registered", "inner.thought",
                "vision.emotion"},
            # A greeting or her own remark must not cut into someone else's
            # conversation; a face result answers the person waiting for it.
            "wait_for_quiet": decision == "need_response" and (
                event.kind in {"vision.known_arrival", "inner.thought"}
                or (event.kind == "vision.emotion" and not event.payload.get("force_output"))
            ),
        }
        self.history.append(row)
        if charge:
            self._charges[id(row)] = charge
            if len(self._charges) > 64:
                self._charges.popitem(last=False)
        return row
