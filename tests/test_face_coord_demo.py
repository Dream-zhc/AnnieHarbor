"""模拟嵌入式发人脸坐标的 demo：消息和嵌入式发的一样，断了会重连，退出前说一声没人了。

摄像头和人脸检测不在这里测（测试环境没有 OpenCV）。"""

import asyncio
import importlib.util
import json
import threading
import time
from pathlib import Path

import pytest
from annie_adapters import load_room_server
from websockets.asyncio.server import serve

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("face_coord_demo", ROOT / "scripts/模拟人脸坐标.py")
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)

URL = "ws://192.168.1.47:8090/robot/roomv3/reb_anniefacecoord_v1"
# 嵌入式 2026-12-25 实际发来的一条；from、room 是 Room 服务补的
SAMPLE = {"type": "vision.perception", "kind": "face", "source": "local", "detected": True,
          "bbox": {"x1": 645.1336669921875, "y1": 125.68095397949219, "x2": 841.0772094726562, "y2": 313.2164764404297},
          "frame": {"width": 1280, "height": 720}, "ts": 1798184009641, "name": "未知",
          "from": "anonymous-e525e75e", "room": "roomv3"}


class Room:
    """One channel of the Room service in a thread: greets, acknowledges, writes down."""

    def __init__(self, ok=True):
        self.ok, self.heard, self.joined, self.clients = ok, [], 0, set()
        self.loop, self.ready = asyncio.new_event_loop(), threading.Event()
        self.thread = threading.Thread(target=self.loop.run_until_complete, args=(self._serve(),), daemon=True)
        self.thread.start()
        assert self.ready.wait(5)

    async def _serve(self):
        self.done = asyncio.Event()
        async with serve(self._client, "127.0.0.1", 0) as server:
            self.url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/robot/roomv3/reb_anniefacecoord_v1"
            self.ready.set()
            await self.done.wait()

    async def _client(self, ws):
        self.joined += 1
        self.clients.add(ws)
        await ws.send(json.dumps({"type": "WELCOME", "ok": self.ok, "room": "roomv3",
                                  "robotId": "reb_anniefacecoord_v1", "clientId": "anonymous-me"}))
        async for raw in ws:
            body = json.loads(raw)
            if body["type"] == "SUBSCRIBE":
                await ws.send(json.dumps({"type": "ACK", "data": {"what": "subscribed"}}))
            else:
                self.heard.append(body)

    def call(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(5)

    async def _drop(self):
        for ws in list(self.clients):
            await ws.close()
        self.clients.clear()

    def drop(self):
        self.call(self._drop())

    def say(self, body):
        async def send():
            for ws in self.clients:
                await ws.send(json.dumps(body))
        self.call(send())

    def close(self):
        self.loop.call_soon_threadsafe(self.done.set)
        self.thread.join(5)


@pytest.fixture
def room():
    server = Room()
    yield server
    server.close()


def until(check, seconds=5):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "waited in vain"
        time.sleep(.01)


def test_the_message_has_exactly_the_fields_the_device_sends():
    sent = demo.message((645.13, 125.68, 195.94, 187.54), 1280, 720)
    ours, theirs = dict(sent), {key: value for key, value in SAMPLE.items() if key not in {"from", "room"}}
    assert abs(ours.pop("ts") - time.time() * 1000) < 2000 and theirs.pop("ts")
    assert list(sent) == [key for key in SAMPLE if key not in {"from", "room"}]
    assert ours.pop("bbox") == pytest.approx(theirs.pop("bbox"), abs=.02) and ours == theirs
    gone = demo.message(None, 1280, 720, "张三")
    assert gone["detected"] is False and "bbox" not in gone and gone["name"] == "张三"


def test_it_goes_to_the_devices_own_channel():
    assert demo.room_url("roomv3") == URL
    assert load_room_server(ROOT / "config/rooms.toml").urls_for_room("roomv3")["facecoord"] == URL


def test_of_two_people_equally_near_it_stays_with_the_one_it_was_watching():
    left, right = (100, 100, 200, 240), (800, 100, 210, 250)
    assert demo.pick([left, right]) == right and demo.pick([left, right], last=(110, 105, 200, 240)) == left
    assert demo.pick([left, (800, 100, 300, 360)], last=left) == (800, 100, 300, 360)  # someone came much nearer
    assert demo.pick([]) is None


def test_it_sends_the_newest_reconnects_and_says_when_nobody_is_left(room):
    sender = demo.Sender(room.url)
    for x in range(5):  # before the connection stands: only the last one is worth sending
        sender.put(demo.message((x, 0, 100, 120), 1280, 720))
    sender.start()
    until(lambda: room.heard)
    assert sender.state == "已连接" and [m["bbox"]["x1"] for m in room.heard] == [4]
    room.drop()
    sender.put(demo.message((7, 0, 100, 120), 1280, 720))
    until(lambda: room.joined == 2)
    sender.put(demo.message((8, 0, 100, 120), 1280, 720))
    until(lambda: room.heard[-1]["bbox"]["x1"] == 8)
    sender.put(demo.message(None, 1280, 720))
    sender.close()
    until(lambda: room.heard[-1]["detected"] is False)
    assert not sender.is_alive()


def test_it_notices_another_device_on_the_same_channel(room):
    sender = demo.Sender(room.url)
    sender.start()
    until(lambda: sender.state == "已连接")
    room.say({**SAMPLE, "from": "anonymous-me"})  # an echo of our own is no other device
    room.say({"type": "language_id", "from": "anonymous-x"})
    sender.put(demo.message(None, 1280, 720))
    until(lambda: room.heard)
    assert not sender.others
    room.say(SAMPLE)
    until(lambda: sender.others)
    sender.close()


def test_it_says_so_when_the_room_cannot_be_reached():
    sender = demo.Sender("ws://127.0.0.1:9/robot/roomv3/reb_anniefacecoord_v1")
    sender.start()
    until(lambda: "没连上" in sender.state)
    sender.close()
    assert not sender.is_alive() and sender.sent == 0
