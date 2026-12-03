"""The mouth service follows robots.toml mouth_enabled (2026-12-03): the brain says which rooms."""

import asyncio
import json
import logging

import pytest
from annie_adapters import load_robots, load_room_server
from annie_core import RobotConfig
from annie_runtime import HarborRuntime
from annie_runtime.viseme_rooms import VisemeRooms, control_url, mouth_rooms

from tests.test_small_head_robot import ROOT, room_server

URL = "ws://localhost:1/robot/annie/reb_viseme"


def welcome(room="annie", channel="reb_viseme"):
    return json.dumps({"type": "WELCOME", "ok": True, "clientId": "c", "robotId": channel,
                       "room": room, "size": 1, "subscriptions": [], "catalog": []})


class FakeWs:
    def __init__(self, *incoming):
        self.incoming = asyncio.Queue()
        for item in incoming:
            self.incoming.put_nowait(item)
        self.sent = []
        self.transport = self
        self.aborted = False

    async def recv(self):
        return await self.incoming.get()

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    def abort(self):
        self.aborted = True


def factory(*sockets):
    queue = list(sockets)
    calls = []

    async def connect(url, **_options):
        calls.append(url)
        return queue.pop(0)
    connect.calls = calls
    return connect


async def until(check, timeout=2.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not check():
        assert loop.time() < deadline
        await asyncio.sleep(0.01)


def test_mouth_rooms_follow_robots_toml_and_the_control_channel_sits_beside_the_rooms():
    robots = load_robots(ROOT / "config/robots.toml")
    assert mouth_rooms(robots) == (["roomv2"], ["roomv3", "roomv4"])  # B and the small head: off
    off_robot = RobotConfig("annie-x", room_id="roomv9", enabled=False)
    assert mouth_rooms([*robots, off_robot])[1] == ["roomv3", "roomv4", "roomv9"]
    assert control_url(load_room_server(ROOT / "config/rooms.toml").room_root) == (
        "ws://192.168.1.47:8090/robot/annie/reb_viseme")


def test_the_brain_announces_its_mouth_rooms_and_hears_what_the_service_serves(caplog):
    async def run():
        ws = FakeWs(welcome(), json.dumps({"type": "viseme.rooms.serving",
                                           "data": {"rooms": ["roomv2", "roomv3"]}}))
        rooms = VisemeRooms(URL, load_robots(ROOT / "config/robots.toml"), socket_factory=factory(ws),
                            interval=0.02)
        with caplog.at_level(logging.INFO, logger="annie_runtime"):
            rooms.start()
            await until(lambda: rooms.announced >= 2 and rooms.serving)
            ws.incoming.put_nowait(json.dumps({"type": "viseme.rooms.serving", "data": {"rooms": ["roomv2"]}}))
            await until(lambda: rooms.serving == ["roomv2"])
            await rooms.close()
        assert ws.sent[0] == {"type": "SUBSCRIBE", "data": {"types": ["*"]}}
        announcement = ws.sent[1]
        assert announcement["type"] == "viseme.rooms"
        assert {key: announcement["data"][key] for key in ("protocol_version", "sender", "on", "off")} == {
            "protocol_version": 1, "sender": "annie_brain", "on": ["roomv2"], "off": ["roomv3", "roomv4"]}
        assert all(message == {**announcement, "ts": message["ts"]} for message in ws.sent[1:])
        snapshot = rooms.snapshot()
        assert (snapshot["url"], snapshot["connected"], snapshot["serving"], snapshot["error"]) == (
            URL, False, ["roomv2"], None)
        assert snapshot["serving_age_ms"] >= 0 and ws.aborted
        assert "还在监听已关嘴型的房间=roomv3" in caplog.text  # an old mouth service is called out
    asyncio.run(run())


def test_only_the_control_channel_is_accepted():
    async def run():
        rooms = VisemeRooms(URL, [RobotConfig("a", room_id="roomv2")],
                            socket_factory=factory(FakeWs(welcome("roomv2", "reb_sam"))))
        with pytest.raises(ValueError, match="control channel"):
            await rooms._session()
        assert not rooms.connected and rooms.announced == 0
    asyncio.run(run())


def test_the_runtime_announces_only_when_told_where_and_shows_it_in_health(tmp_path):
    async def run():
        robots = load_robots(ROOT / "config/robots.toml")
        assert HarborRuntime(robots, tmp_path / "none.db", room_server()).health()["viseme_control"] is None
        ws = FakeWs(welcome())
        connect = factory(ws)
        runtime = HarborRuntime(robots, tmp_path / "rooms.db", room_server(),
                                viseme_control_url=URL, viseme_socket_factory=connect)
        await runtime.start()
        try:
            await until(lambda: runtime.viseme_rooms.announced >= 1)
            control = runtime.health()["viseme_control"]
            assert (control["on"], control["off"], control["connected"]) == (
                ["roomv2"], ["roomv3", "roomv4"], True)
            assert connect.calls == [URL]
        finally:
            await runtime.close()
        assert runtime.viseme_rooms.task is None and ws.aborted
    asyncio.run(run())
