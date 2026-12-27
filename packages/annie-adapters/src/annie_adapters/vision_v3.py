"""What Vision V3 sees of the people in front of her, for the 3D face. Receive only.

One WebSocket per robot to /ws/v3/brain/{robot_id}. gaze_summary says who is there, how far
away, whether they face her and what they hold; vision_feedback is one look at the picture and
names the expression. V3 sends no positions here: where to look stays with reb_anniefacecoord_v1.

Answering questions about the picture (sending asr / ask_vision) is the dialogue half of
《大脑接入 Vision V3》 and is not done here. V3 serves several brain connections per robot.
"""

import asyncio
import json
import logging
import time

from annie_adapters.net import room_connect

log = logging.getLogger(__name__)
RETRY_SECONDS = (1, 2, 4, 8, 15)
VISIBLE_SECONDS = 5  # connected but silent this long: no picture, the last people are not there now
SUMMARY_HZ = 5  # someone turning to her is only in the regular summary, not pushed at once
MAX_MESSAGE_BYTES = 1 << 20
QUEUE_LIMIT = 16
PERSON_FIELDS = ("person_id", "name", "label", "identity_state", "distance_m", "facing_robot",
                 "lip_speaking", "is_waving", "liveness_ok")


def for_face(message):
    """The part of a V3 message the face uses, or None. No scene text leaves this module."""
    kind = message.get("type")
    if kind == "gaze_summary" and isinstance(message.get("people"), list):
        target = message.get("gaze_target")
        events = message.get("events")
        return {"type": kind,
                "people": [{key: person.get(key) for key in PERSON_FIELDS}
                           for person in message["people"] if isinstance(person, dict)][:16],
                "gaze_target": {"target_person_id": target.get("target_person_id")
                                if isinstance(target, dict) else None},
                "events": [str(event)[:80] for event in events[:32]]
                if isinstance(events, list) else []}
    feedback = message.get("feedback")
    if kind == "vision_feedback" and isinstance(feedback, dict):
        return {"type": kind, "feedback": {
            key: feedback.get(key) for key in ("status", "emotion", "emotion_intensity")}}
    return None


class VisionV3Client:
    def __init__(self, url, robot_id, *, token=None, connect=room_connect,
                 retry_seconds=RETRY_SECONDS, clock=time.monotonic):
        self.robot_id = robot_id
        self.url = f"{url.rstrip('/')}/ws/v3/brain/{robot_id}?gaze_summary_hz={SUMMARY_HZ}"
        self.headers = {"Authorization": f"Bearer {token}"} if token else None
        self.connect, self.retry_seconds, self.clock = connect, retry_seconds, clock
        self.connected = False
        self.error = None
        self.seen_at = None
        self.messages = 0
        self.latest = None
        self.listeners = set()
        self.task = None

    def start(self):
        if self.task is None:
            self.task = asyncio.create_task(self._run(), name=f"vision-v3:{self.robot_id}")

    async def close(self):
        task, self.task = self.task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def visible(self):
        return bool(self.connected and self.seen_at is not None
                    and self.clock() - self.seen_at < VISIBLE_SECONDS)

    def snapshot(self):
        return {"connected": self.connected, "visible": self.visible(),
                "messages": self.messages, "error": self.error}

    def subscribe(self):
        """Everything from now on, beginning with who is there at the moment."""
        queue = asyncio.Queue(QUEUE_LIMIT)
        if self.visible() and self.latest is not None:
            queue.put_nowait(self.latest)
        self.listeners.add(queue)
        return queue

    def unsubscribe(self, queue):
        self.listeners.discard(queue)

    async def _run(self):
        failures = 0
        while True:
            before = self.messages
            try:
                async with self.connect(self.url, additional_headers=self.headers,
                                        max_size=MAX_MESSAGE_BYTES) as socket:
                    self.connected, self.error = True, None
                    log.info("vision_v3 robot=%s connected", self.robot_id)
                    async for raw in socket:
                        self._receive(raw)
                self.error = "closed"
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # V3 may be off, restarting or refusing the token
                self.error = type(exc).__name__
            finally:
                self.connected = False
            failures = 1 if self.messages > before else failures + 1
            wait = self.retry_seconds[min(failures, len(self.retry_seconds)) - 1]
            log.log(logging.INFO if failures > 1 else logging.WARNING,
                    "vision_v3 robot=%s lost error=%s retry_s=%s", self.robot_id, self.error, wait)
            await asyncio.sleep(wait)

    def _receive(self, raw):
        try:
            message = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(message, dict) or message.get("robot_id") != self.robot_id:
            return
        item = for_face(message)
        if item is None:
            return
        self.messages += 1
        if item["type"] == "gaze_summary":
            self.seen_at, self.latest = self.clock(), item
        for queue in tuple(self.listeners):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(item)
