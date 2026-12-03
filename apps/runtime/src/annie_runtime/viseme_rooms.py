"""The mouth service follows robots.toml mouth_enabled (2026-12-03).

The Windows tts_viseme used to listen to the rooms fixed by its start options
(room, roomv2, roomv3). Every few seconds the brain now says on the Room's
annie/reb_viseme channel which robot rooms want mouths (on) and which do not
(off); the mouth service starts and stops its room listeners from that and
answers on the same channel with viseme.rooms.serving, the rooms it really
serves. Protocol: sidecars/tts_viseme/外部项目接入协议.md.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid

from annie_adapters import parse_room_welcome
from annie_adapters.net import room_connect

CONTROL_ROOM = "annie"
CONTROL_CHANNEL = "reb_viseme"
ANNOUNCE_SECONDS = 5.0
logger = logging.getLogger("annie_runtime")


def control_url(room_root: str) -> str:
    return f"{room_root.rstrip('/')}/{CONTROL_ROOM}/{CONTROL_CHANNEL}"


def mouth_rooms(configs):
    """(on, off): rooms of running robots with a mouth, and every other room in robots.toml."""
    on = sorted({config.room_id for config in configs if config.enabled and config.mouth_enabled})
    return on, sorted({config.room_id for config in configs} - set(on))


class VisemeRooms:
    def __init__(self, url, configs, *, socket_factory=room_connect, interval=ANNOUNCE_SECONDS,
                 timeout=3.0, clock=time.monotonic):
        self.url, self.socket_factory, self.interval = url, socket_factory, interval
        self.timeout, self.clock = timeout, clock
        self.on, self.off = mouth_rooms(configs)
        self.instance_id = f"brain-{uuid.uuid4().hex[:12]}"
        self.connected = False
        self.announced = 0
        self.serving = None  # the rooms the mouth service last said it serves
        self.serving_at = None
        self.error = None
        self.task = None

    def message(self):
        return {"type": "viseme.rooms", "description": "开了嘴型的机器人房间",
                "ts": time.time_ns() // 1_000_000,
                "data": {"protocol_version": 1, "sender": "annie_brain",
                         "instance_id": self.instance_id, "on": self.on, "off": self.off}}

    def hear(self, message):
        if not isinstance(message, dict) or message.get("type") != "viseme.rooms.serving":
            return
        data = message.get("data")
        rooms = data.get("rooms") if isinstance(data, dict) else None
        if not isinstance(rooms, list) or not all(isinstance(room, str) for room in rooms):
            return
        rooms = sorted(set(rooms))
        if rooms != self.serving:
            stray = sorted(set(rooms) & set(self.off))
            (logger.warning if stray else logger.info)(
                "嘴型服务在给这些房间出嘴型 serving=%s on=%s%s", ",".join(rooms) or "none",
                ",".join(self.on) or "none", f" 还在监听已关嘴型的房间={','.join(stray)}" if stray else "")
        self.serving, self.serving_at = rooms, self.clock()

    def snapshot(self):
        age = None if self.serving_at is None else int((self.clock() - self.serving_at) * 1000)
        return {"url": self.url, "on": self.on, "off": self.off, "connected": self.connected,
                "announced": self.announced, "serving": self.serving, "serving_age_ms": age,
                "error": self.error}

    def start(self):
        if self.task is None:
            logger.info("嘴型房间 on=%s off=%s 发到 %s", ",".join(self.on) or "none",
                        ",".join(self.off) or "none", self.url)
            self.task = asyncio.create_task(self.run(), name="harbor:viseme-rooms")

    async def close(self):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def run(self):
        backoff = 1.0
        while True:
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                if error != self.error:
                    logger.warning("嘴型房间控制通道断开 url=%s error=%s", self.url, error)
                self.error = error
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 15.0)

    async def _session(self):
        ws = await self.socket_factory(self.url, open_timeout=self.timeout, close_timeout=2)
        try:
            async with asyncio.timeout(self.timeout):
                welcome = parse_room_welcome(json.loads(await ws.recv()))
            if (welcome.room, welcome.robot_id) != (CONTROL_ROOM, CONTROL_CHANNEL):
                raise ValueError("Room WELCOME is not the annie/reb_viseme control channel")
            await ws.send(json.dumps({"type": "SUBSCRIBE", "data": {"types": ["*"]}}))
            self.connected, self.error = True, None
            loop = asyncio.get_running_loop()
            while True:
                await ws.send(json.dumps(self.message(), ensure_ascii=False, separators=(",", ":")))
                self.announced += 1
                deadline = loop.time() + self.interval
                while (left := deadline - loop.time()) > 0:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=left)
                    except TimeoutError:
                        break
                    if isinstance(raw, str):
                        try:
                            self.hear(json.loads(raw))
                        except ValueError:
                            pass
        finally:
            self.connected = False
            ws.transport.abort()
