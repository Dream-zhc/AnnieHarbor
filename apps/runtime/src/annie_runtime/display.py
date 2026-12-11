"""Async reb_display relay. Never awaited by speech, TTS, or the PCM pump."""

import asyncio
import logging
import time

logger = logging.getLogger(__name__)

QUEUE_LIMIT = 32
TEXT_LIMIT = 2000

# Kinds that produce a display.event, plus wake-touching kinds that only refresh wake.state.
DISPLAY_KINDS = frozenset({
    "transcript.delta", "transcript.final_preview",
    "text.delta", "text.done",
    "turn.started", "turn.done",
    "action.state", "session.ready", "session.error",
    # 2026-10-21: playback, ignored speech and decisions for the big screen.
    "tts.playback.started", "tts.playback.resumed", "tts.playback.held",
    "tts.playback.stopped", "tts.playback.drained",
    "transcript.ambient", "transcript.ignored", "transcript.dropped", "ambient.heard",
    "addressee.decided", "action.auto_decided",
    "emotion.perceived", "emotion.delta", "emotion.output",
})
PLAYBACK_STATES = {"tts.playback.started": "playing", "tts.playback.resumed": "playing",
                   "tts.playback.held": "held", "tts.playback.stopped": "stopped",
                   "tts.playback.drained": "drained"}
# Why a heard sentence got no reply.
IGNORED_REASONS = {"not_addressed": "不是对机器人说的", "ambient_audio": "实时模型判为环境音",
                   "self_echo": "机器人自己的回声", "turn_invalid": "实时模型判为不完整",
                   "asleep": "休眠时听到"}
WAKE_TOUCH_KINDS = frozenset({
    "speech.started", "speech.stopped", "transcript.done",
    "tts.playback.drained", "wakeword.detected", "wakeword.sleep_command",
    "wakeword.error", "session.ready", "turn.done",
})
DISPLAY_NOTIFY_KINDS = DISPLAY_KINDS | WAKE_TOUCH_KINDS

_LABELS = {
    "transcript.delta": "用户语音识别中间文本",
    "transcript.final_preview": "用户语音识别待确认文本",
    "text.delta": "机器人回复中间文本",
    "text.done": "机器人回复文本结束",
    "turn.started": "一轮对话开始",
    "turn.done": "一轮对话结束",
    "wake.state": "唤醒状态",
    "action.state": "动作或表情指令状态",
    "session.ready": "实时模型已连接",
    "session.error": "实时模型异常",
    "playback.state": "扬声器播放状态",
    "speech.ignored": "听到但没有回复",
    "decision": "决策",
    "emotion.perceived": "大脑情绪感知",
    "emotion.delta": "大脑情绪实时流式输出",
    "emotion.output": "大脑情绪输出",
}


def _clip(value, limit=TEXT_LIMIT):
    if value is None:
        return ""
    return str(value)[:limit]


def wake_fields(client):
    """Public wake lamp only. Detector paths and thresholds stay inside the process."""
    wake = getattr(client, "wake", None)
    if wake is None:
        return {"enabled": False, "state": None, "candidate_speech": False,
                "deadline_remaining_ms": None, "last_keyword": None, "error": None}
    snap = wake.snapshot()
    return {
        "enabled": True,
        "state": snap.get("state"),
        "candidate_speech": bool(snap.get("candidate_speech")),
        "deadline_remaining_ms": snap.get("deadline_remaining_ms"),
        "last_keyword": snap.get("last_keyword"),
        "error": snap.get("error"),
    }


def _wake_key(fields):
    remaining = fields.get("deadline_remaining_ms")
    bucket = None if remaining is None else int(remaining) // 1000
    return (fields.get("enabled"), fields.get("state"), fields.get("candidate_speech"),
            fields.get("error"), fields.get("last_keyword"), bucket)


def build_display_message(kind, event, robot_id, room_id):
    """One display.event, or None when this internal kind is not for the screen."""
    extra = None
    if kind == "transcript.delta":
        extra = {"item_id": event.get("item_id"), "text": _clip(event.get("text")),
                 "stash": _clip(event.get("stash"))}
    elif kind == "transcript.final_preview":
        extra = {"item_id": event.get("item_id"), "text": _clip(event.get("text"))}
    elif kind == "text.delta":
        extra = {"turn_id": event.get("turn_id"), "text": _clip(event.get("text")),
                 "delta": _clip(event.get("delta"))}
    elif kind == "text.done":
        extra = {"turn_id": event.get("turn_id"), "text": _clip(event.get("text"))}
    elif kind == "turn.started":
        extra = {"turn_id": event.get("turn_id"), "user_text": _clip(event.get("user_text"))}
    elif kind == "turn.done":
        extra = {"turn_id": event.get("turn_id"), "text": _clip(event.get("text")),
                 "status": event.get("status")}
    elif kind == "action.state":
        extra = {"call_id": event.get("call_id"), "turn_id": event.get("turn_id"),
                 "action_kind": event.get("action_kind"), "action_value": event.get("action_value"),
                 "status": event.get("status"), "generation": event.get("generation"),
                 # Only a device receipt status may claim motion, never a bare flag.
                 "real_device_executed": event.get("real_device_executed") is True
                 and str(event.get("status", "")).startswith("device_")}
    elif kind == "session.ready":
        extra = {}
    elif kind == "session.error":
        extra = {"error": _clip(event.get("error"), 200)}
    elif kind in PLAYBACK_STATES:
        kind, extra = "playback.state", {
            "turn_id": event.get("turn_id") or event.get("conversation_id"),
            "state": PLAYBACK_STATES[kind], "source": event.get("source")}
    elif kind in {"transcript.ambient", "transcript.ignored", "transcript.dropped",
                  "ambient.heard"}:
        reason = event.get("reason") or event.get("source") or "ambient_audio"
        if kind == "ambient.heard" and reason != "asleep":
            return None  # a declined sentence is already sent as transcript.ambient
        if not event.get("text"):
            return None
        kind, extra = "speech.ignored", {
            "item_id": event.get("item_id"), "text": _clip(event.get("text"), 80),
            "reason": reason, "reason_label": IGNORED_REASONS.get(reason, reason)}
    elif kind == "addressee.decided":
        kind, extra = "decision", {
            "decision": "addressee", "item_id": event.get("item_id"),
            "result": event.get("verdict"), "choice": event.get("choice"),
            "confidence": event.get("confidence"), "judge": event.get("judge"),
            "model": event.get("model"),
            "latency_ms": event.get("latency_ms"), "text": _clip(event.get("text"), 80),
            "summary": ("对机器人说，回复" if event.get("verdict") == "robot"
                        else "不是对机器人说的，不回复")}
    elif kind == "action.auto_decided":
        accepted = event.get("script") is not None
        kind, extra = "decision", {
            "decision": "expression", "turn_id": event.get("turn_id"),
            "result": event.get("script") if accepted else "none",
            "choice": event.get("choice"), "confidence": event.get("confidence"),
            "judge": event.get("source"), "model": event.get("model"),
            "latency_ms": event.get("latency_ms"),
            "summary": f"做表情 {event.get('choice')}" if accepted else "不做表情"}
    elif kind == "emotion.perceived":
        present = bool(event.get("person_present"))
        extra = {
            "cycle_id": event.get("cycle_id"),
            "person_present": present,
            "people_count": event.get("people_count") if present else 0,
            "subject": _clip(event.get("display_subject") or "面前这位朋友", 24)
            if present else None,
            "face_position": (_clip(event.get("face_position"), 32) or None) if present else None,
            "face_action": (_clip(event.get("face_action"), 48) or None) if present else None,
            "raw_expression": (_clip(event.get("raw_expression"), 24) or None) if present else None,
            "emotion": event.get("emotion") if present else None,
            "emotion_label": _clip(event.get("emotion_label"), 24) if present else "无人画面",
            "emoji": _clip(event.get("emoji"), 8) if present else "👀",
            "intensity": event.get("intensity") if present else None,
            "intensity_label": _clip(event.get("intensity_label"), 16) if present else "无",
            "confidence": event.get("confidence") if present else None,
            "decision_model": event.get("decision_model"),
            "decision_emotion": event.get("decision_emotion"),
            "decision_emotion_label": _clip(event.get("decision_emotion_label"), 24) or None,
            "decision_confidence": event.get("decision_confidence"),
            "has_person_confidence": event.get("has_person_confidence"),
            "decision_top_emotions": list(event.get("decision_top_emotions") or ())[:4],
            "perception_text": _clip(
                event.get("display_perception_text") or event.get("perception_text"), 300),
            "source": event.get("source"),
            "has_image": bool(event.get("has_image")),
            "model": event.get("model"),
            "latency_ms": event.get("latency_ms"),
        }
    elif kind == "emotion.delta":
        field = event.get("field")
        if field not in {"perception", "thinking", "output", "tone"}:
            return None
        extra = {
            "cycle_id": event.get("cycle_id"),
            "field": field,
            "delta": _clip(event.get("display_delta") or event.get("delta"), 120),
            "text": _clip(event.get("display_text") or event.get("text"), 320),
            "done": bool(event.get("done")),
            "emotion": event.get("emotion"),
            "emotion_label": _clip(event.get("emotion_label"), 24) or None,
            "emoji": _clip(event.get("emoji"), 8) or None,
        }
    elif kind == "emotion.output":
        extra = {
            "cycle_id": event.get("cycle_id"),
            "stage": event.get("stage") or "executed",
            "emotion": event.get("emotion"),
            "emotion_label": _clip(event.get("emotion_label"), 24),
            "emoji": _clip(event.get("emoji"), 8),
            "decision_emotion": event.get("decision_emotion"),
            "decision_emotion_label": _clip(event.get("decision_emotion_label"), 24) or None,
            "decision_confidence": event.get("decision_confidence"),
            "decision_output_mode": event.get("decision_output_mode"),
            "perception_text": _clip(
                event.get("display_perception_text") or event.get("perception_text"), 300),
            "thinking_text": _clip(
                event.get("display_thinking_text") or event.get("thinking_text"), 240),
            "output_mode": event.get("output_mode"),
            "output_mode_label": _clip(event.get("output_mode_label"), 24),
            "channels": list(event.get("channels") or ()),
            "output_text": _clip(
                event.get("display_output_text") or event.get("output_text"), 240),
            "reply_tone": _clip(
                event.get("display_reply_tone") or event.get("reply_tone"), 160) or None,
            "dialogue_injected": bool(event.get("dialogue_injected")),
            "action_script": event.get("action_script"),
            "action_name": _clip(event.get("action_name"), 24) or None,
            "action_status": event.get("action_status"),
            "expression": event.get("expression"),
            "sound_cue": _clip(event.get("sound_cue"), 24) or None,
            "speech_text": _clip(event.get("speech_text"), 300) or None,
            "speech_status": event.get("speech_status"),
            "turn_id": event.get("turn_id"),
            "gate_reason": event.get("gate_reason"),
            "model": event.get("model"),
            "latency_ms": event.get("latency_ms"),
        }
    if extra is None:
        return None
    return {
        "type": "display.event",
        "description": _LABELS[kind],
        "ts": event.get("ts_ms"),
        "data": {"sender": "brain", "robot_id": robot_id, "room_id": room_id,
                 "event": kind, **extra},
    }


class DisplayOutbox:
    """One worker per robot. Partial ASR/reply text keeps only the latest copy."""

    def __init__(self, publisher, robot_id, room_id, wake_reader):
        self._publisher = publisher
        self.robot_id = robot_id
        self.room_id = room_id
        self._wake_reader = wake_reader
        self._queue = asyncio.Queue(maxsize=QUEUE_LIMIT)
        self._latest = {}
        self._queued = set()
        self._wake_key = None
        self._task = None
        self._closed = False

    def observe(self, kind, event):
        message = build_display_message(kind, event, self.robot_id, self.room_id)
        if message is not None:
            if kind in {"transcript.delta", "text.delta"}:
                item = event.get("item_id") or event.get("turn_id") or ""
                self._offer_partial(f"{kind}:{item}", message)
            elif kind == "emotion.delta":
                cycle = event.get("cycle_id") or ""
                field = event.get("field") or ""
                self._offer_partial(f"emotion.delta:{cycle}:{field}", message)
            elif kind in PLAYBACK_STATES:
                self._offer_partial("playback.state", message)  # only the newest state
            else:
                self._offer_once(message)
        if kind in WAKE_TOUCH_KINDS or kind in {"turn.started", "transcript.delta"}:
            self.note_wake()

    def note_wake(self):
        if self._closed:
            return
        fields = self._wake_reader()
        key = _wake_key(fields)
        if key == self._wake_key:
            return
        self._wake_key = key
        self._offer_partial("wake.state", {
            "type": "display.event",
            "description": _LABELS["wake.state"],
            "ts": time.time_ns() // 1_000_000,
            "data": {"sender": "brain", "robot_id": self.robot_id, "room_id": self.room_id,
                     "event": "wake.state", **fields},
        })

    def _offer_partial(self, key, message):
        if self._closed:
            return
        self._latest[key] = message
        if key in self._queued:
            return
        self._queued.add(key)
        if not self._put(key):
            self._queued.discard(key)

    def _offer_once(self, message):
        if self._closed:
            return
        self._put(message)

    def _put(self, token):
        self._ensure_worker()
        try:
            self._queue.put_nowait(token)
            return True
        except asyncio.QueueFull:
            pass
        try:
            dropped = self._queue.get_nowait()
        except asyncio.QueueEmpty:
            return False
        if isinstance(dropped, str):
            self._queued.discard(dropped)
        try:
            self._queue.put_nowait(token)
            return True
        except asyncio.QueueFull:
            return False

    def _ensure_worker(self):
        if self._task is not None and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._task = loop.create_task(self._run(), name=f"display:{self.robot_id}")

    async def _run(self):
        while not self._closed:
            token = await self._queue.get()
            if isinstance(token, str):
                self._queued.discard(token)
                message = self._latest.pop(token, None)
            else:
                message = token
            if message is None or self._closed:
                continue
            try:
                await self._publisher.publish(message)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("display publish robot=%s failed: %s",
                               self.robot_id, type(exc).__name__)

    async def close(self):
        self._closed = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        close = getattr(self._publisher, "close", None)
        if close is not None:
            await close()
