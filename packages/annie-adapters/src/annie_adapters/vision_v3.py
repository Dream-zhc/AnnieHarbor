"""Vision V3 (robot_vision_v3), the service behind one robot's camera, over its brain WebSocket.

Out: every finished sentence of the user (`asr`), so V3 looks at what is being talked about, and
questions of the brain's own (`directive`). In: `vision_feedback`, one look put into words, and
`gaze_target`, who is in the picture, on every frame. One connection per robot; V3 knows a robot by
the same robot_id and keeps no clock of ours: times go out as “so many ms ago”.

Wire format: docs/PROTOCOL_V3.md of that repository, branch claude/practical-allen-7sw22h (0f83d5f).
What it means for her is decided in annie_runtime.eyes.
"""

import asyncio
import base64
import json
import logging
import ssl
import time
from urllib.parse import urlparse
from uuid import uuid4

from annie_adapters.net import room_connect

log = logging.getLogger(__name__)
RETRY_SECONDS = (1, 2, 4, 8, 15)
UNKNOWN_RETRY_SECONDS = 60  # V3 does not know this robot or the token is wrong: that takes a person
VISIBLE_SECONDS = 5  # connected but silent this long: the camera sends no picture
SEND_SECONDS = 2
PING_SECONDS, PONG_SECONDS = 5, 8  # over the internet a line may die silently: noticed in 13 s, not in 40
GAZE_HZ = 4  # of 15 frames a second; she takes in one (annie_runtime.eyes), the rest only fills the line
MAX_MESSAGE_BYTES = 1 << 20


def websocket_base(url):
    """ws://host:port of V3; http:// is what people copy from a browser."""
    text = str(url or "").strip().rstrip("/")
    if text.startswith("http"):
        text = "ws" + text[4:]
    parsed = urlparse(text)
    if (parsed.scheme not in {"ws", "wss"} or not parsed.hostname or parsed.path or parsed.query
            or parsed.username or parsed.password):
        raise ValueError("ANNIE_VISION_V3_URL 应形如 ws://<V3主机>:8780 或 wss://<V3公网IP>:8780，不带路径、参数和密码")
    return text


def only_trusting(certificate):
    """V3 at a bare address has a certificate that nobody vouches for. Its `make-cert` prints that
    certificate as one line; she is given the line and accepts nothing else."""
    try:
        return ssl.create_default_context(cadata=base64.b64decode(certificate, validate=True))
    except (ValueError, ssl.SSLError):
        raise ValueError("ANNIE_VISION_V3_CERT 不完整：把 V3 的 make-cert 打印的那一行整行粘过来") from None


class VisionV3Client:
    """on_people(gaze_target) and on_look(feedback) are called with the inner part of each message;
    a sentence V3 did not look at comes back through on_look with status "skipped"."""

    def __init__(self, url, robot_id, *, token=None, certificate=None, connect=room_connect,
                 retry_seconds=RETRY_SECONDS, clock=time.monotonic):
        self.robot_id = robot_id
        self.url = f"{websocket_base(url)}/ws/v3/brain/{robot_id}?gaze_hz={GAZE_HZ}"
        self.headers = {"Authorization": f"Bearer {token}"} if token else None
        if certificate and not self.url.startswith("wss://"):
            raise ValueError("填了 ANNIE_VISION_V3_CERT，ANNIE_VISION_V3_URL 就要写 wss://，不然没有加密")
        self.tls = {"ssl": only_trusting(certificate)} if certificate else {}
        self.connect, self.retry_seconds, self.clock = connect, retry_seconds, clock
        self.on_people = self.on_look = None
        self.connected = False
        self.error = None
        self.seen_at = None  # the last frame V3 told about
        self.messages = 0
        self.socket = None
        self.waiting = {}  # request_id -> Future of a directive's result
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
        """V3 is there and gets pictures from this robot's camera."""
        return bool(self.connected and self.seen_at is not None
                    and self.clock() - self.seen_at < VISIBLE_SECONDS)

    def snapshot(self):
        latency = getattr(self.socket, "latency", 0)  # 0 until the first ping has come back
        return {"connected": self.connected, "visible": self.visible(), "messages": self.messages,
                "rtt_ms": round(latency * 1000, 1) if latency else None, "error": self.error}

    # ---- out ----------------------------------------------------------------------------------
    async def tell(self, text, utterance_id, *, started_ago_ms=None, ended_ago_ms=None,
                   speaker=None, speaker_confidence=None):
        """What the user said; the look at it comes back with the same utterance_id. False: not sent."""
        fields = {"speech_started_ago_ms": started_ago_ms, "speech_ended_ago_ms": ended_ago_ms,
                  "speaker_name": speaker, "speaker_confidence": speaker_confidence}
        return await self._send({"type": "asr", "payload": {
            "robot_id": self.robot_id, "utterance_id": utterance_id, "text": text, "is_final": True,
            **{key: value for key, value in fields.items() if value is not None}}})

    async def direct(self, action, *, seconds, **fields):
        """One directive and its result. {"ok": False, "error": ...} when V3 does not answer."""
        request_id = "annie_" + uuid4().hex[:16]
        future = self.waiting[request_id] = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(seconds):
                if not await self._send({"type": "directive", "payload": {
                        "robot_id": self.robot_id, "request_id": request_id, "action": action, **fields}}):
                    return {"ok": False, "error": "unreachable"}
                return await future
        except TimeoutError:
            return {"ok": False, "error": "timeout"}
        finally:
            self.waiting.pop(request_id, None)

    async def _send(self, message):
        socket = self.socket
        if socket is None:
            return False
        try:
            async with asyncio.timeout(SEND_SECONDS):
                await socket.send(json.dumps(message, ensure_ascii=False))
        except Exception:  # the reader sees the same broken line and connects again
            return False
        return True

    # ---- in -----------------------------------------------------------------------------------
    async def _run(self):
        failures = 0
        while True:
            before, refused = self.messages, False
            try:
                async with self.connect(self.url, additional_headers=self.headers, max_size=MAX_MESSAGE_BYTES,
                                        ping_interval=PING_SECONDS, ping_timeout=PONG_SECONDS,
                                        close_timeout=1, **self.tls) as socket:
                    self.socket, self.connected, self.error = socket, True, None
                    log.info("vision_v3 robot=%s connected encrypted=%s", self.robot_id,
                             self.url.startswith("wss://"))
                    async for raw in socket:
                        self._receive(raw)
                self.error = "closed"
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # V3 may be off, restarting or refusing the token
                status = getattr(getattr(exc, "response", None), "status_code", None)
                refused = status in {401, 403, 404}
                self.error = f"http_{status}" if status else type(exc).__name__
            finally:
                self.socket, self.connected = None, False
                for future in self.waiting.values():
                    if not future.done():
                        future.set_result({"ok": False, "error": "unreachable"})
            failures = 1 if self.messages > before else failures + 1
            wait = (max(UNKNOWN_RETRY_SECONDS, self.retry_seconds[-1]) if refused
                    else self.retry_seconds[min(failures, len(self.retry_seconds)) - 1])
            log.log(logging.INFO if failures > 1 else logging.WARNING,
                    "vision_v3 robot=%s lost error=%s retry_s=%s", self.robot_id, self.error, wait)
            await asyncio.sleep(wait)

    def _receive(self, raw):
        try:
            message = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(message, dict) or message.get("robot_id", self.robot_id) != self.robot_id:
            return
        kind = message.get("type")
        if kind == "gaze_target" and isinstance(message.get("gaze_target"), dict):
            self.messages += 1
            self.seen_at = self.clock()
            self._tell_owner(self.on_people, message["gaze_target"])
        elif kind == "vision_feedback" and isinstance(message.get("feedback"), dict):
            self.messages += 1
            self._tell_owner(self.on_look, message["feedback"])
        elif kind == "asr_ack" and message.get("triggered") is False:
            self._tell_owner(self.on_look, {"status": "skipped", "utterance_id": message.get("utterance_id")})
        elif kind == "directive_result" and isinstance(message.get("result"), dict):
            self._settle(message["result"].get("request_id"), message["result"])
        elif kind == "error":
            log.warning("vision_v3 robot=%s refused code=%s detail=%s", self.robot_id,
                        message.get("code"), str(message.get("detail"))[:160])
            self._settle(message.get("request_id"), {"ok": False, "error": str(message.get("code"))[:48]})

    def _settle(self, request_id, result):
        future = self.waiting.get(request_id)
        if future is not None and not future.done():
            future.set_result(result)

    def _tell_owner(self, callback, content):
        if callback is None:
            return
        try:
            callback(content)
        except Exception:  # one odd message must not cost the connection
            log.exception("vision_v3 robot=%s message not understood", self.robot_id)


class V3Faces:
    """V3's face library behind the calls of face_registry.FaceRegistry: “记住我，我叫小明”.

    V3 learns a face in about two seconds and answers once, at the end; FaceService polls."""

    LEARN_SECONDS = 15  # V3 gives up after ten

    def __init__(self, client):
        self.client = client
        self.learning = {}  # face_id -> (name, wanted samples, task)

    async def people(self):
        result = await self.client.direct("list_faces", seconds=5)
        if not result.get("ok"):
            return {"ok": False, "error": result.get("error") or "unknown_error"}
        return {"ok": True, "people": [
            {"face_id": str(row.get("name") or "")[:64], "name": str(row.get("name") or "")[:40],
             "samples": row.get("views"), "registration_state": "completed"}
            for row in result.get("people") or () if isinstance(row, dict)]}

    async def register(self, name, samples):
        if any(not task.done() for _name, _samples, task in self.learning.values()):
            return {"ok": False, "error": "registration_in_progress"}
        if not self.client.connected:
            return {"ok": False, "error": "unreachable"}
        face_id = uuid4().hex[:16]
        self.learning = {face_id: (name, samples, asyncio.create_task(self.client.direct(
            "remember_face", seconds=self.LEARN_SECONDS, target_name=name)))}
        return {"ok": True, "face_id": face_id}

    async def registration(self, face_id):
        if face_id not in self.learning:
            return {"ok": False, "error": "registration_not_found"}
        _name, samples, task = self.learning[face_id]
        if not task.done():
            return {"ok": True, "state": "progress", "saved": 0, "target_samples": samples}
        result = task.result()
        views = result.get("views") if type(result.get("views")) is int else 0
        return {"ok": True, "state": "completed" if result.get("ok") else "failed",
                "saved": views, "target_samples": max(views, 1), "error": result.get("error")}

    async def delete(self, name):
        result = await self.client.direct("forget_face", seconds=5, target_name=name)
        return {"ok": bool(result.get("ok")), "error": result.get("error")}

    async def close(self):
        for _name, _samples, task in self.learning.values():
            task.cancel()
