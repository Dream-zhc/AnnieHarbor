"""B (annie-b) is the third head, beside 大头 and 小头 (2026-12-03): its own Room roomv3 and board
192.168.1.181. Like the small head it has no wake word and no mouth, runs cloud AEC and borrows the
big head's camera room, the one LiveKit stream there is; its actions are the big head's."""

import tomllib

from annie_adapters import load_robots
from annie_adapters.livekit_frames import LiveKitFrames
from annie_runtime import HarborRuntime
from annie_runtime.__main__ import cloud_aec_robots, vision_intent_options

from tests.test_phase5 import FakeSocket
from tests.test_phase7_runtime import Publisher
from tests.test_small_head_robot import BIG_ALLOWLIST, CATALOG, ROOM_ROOT, ROOT, room_server
from tests.test_vision_look_decision import looking

AEC_ON = {"ANNIE_CLOUD_AEC_ENABLED": "1"}
LIVEKIT_ENV = {"ANNIE_EXHIBIT_LIVEKIT_URL": "ws://192.168.1.13:7880",
               "ANNIE_EXHIBIT_LIVEKIT_API_KEY": "devkey",
               "ANNIE_EXHIBIT_LIVEKIT_API_SECRET": "lk-secret",
               "ANNIE_EXHIBIT_LIVEKIT_ROOM_ANNIE_A": "robot-test"}


def shipped():
    return load_robots(ROOT / "config/robots.toml")


def shipped_runtime(tmp_path, name, **options):
    """robots.toml as shipped; the Room, the clouds and the LiveKit server are fakes."""
    return HarborRuntime(shipped(), tmp_path / f"{name}.db", room_server(), realtime_key="fake",
                         realtime_socket_factory=FakeSocket, tts_voice="test",
                         room_tts_factory=Publisher, room_action_factory=Publisher,
                         action_catalog=CATALOG, action_allowlist=BIG_ALLOWLIST, **options)


def test_robots_toml_gives_b_roomv3_and_the_small_heads_switches():
    robots = {robot.robot_id: robot for robot in shipped()}
    b, big, small = robots["annie-b"], robots["annie-a"], robots["annie-small"]
    assert (b.room_id, b.enabled, b.listen_enabled, b.publish_enabled) == ("roomv3", True, True, False)
    switches = (b.wake_enabled, b.aec_enabled, b.mouth_enabled, b.camera_enabled, b.livekit_room_of)
    assert switches == (False, True, False, True, "annie-a") == (
        small.wake_enabled, small.aec_enabled, small.mouth_enabled, small.camera_enabled,
        small.livekit_room_of)
    # The big head's table and allowlist; only the small head has a table of its own.
    assert (b.action_catalog, b.actions) == (big.action_catalog, big.actions) == ("", ())
    # One robot per Room: three heads, three Rooms.
    assert sorted(robot.room_id for robot in robots.values()) == ["roomv2", "roomv3", "roomv4"]
    assert cloud_aec_robots(list(robots.values()), AEC_ON) == ("annie-a", "annie-b", "annie-small")
    assert cloud_aec_robots(list(robots.values()), {}) == ()


def test_b_listens_without_a_wake_word_or_mouth_in_roomv3_and_reports_its_own_board(tmp_path):
    runtime = shipped_runtime(tmp_path, "b-head", wake_detector=object(),
                              cloud_aec_robots=cloud_aec_robots(shipped(), AEC_ON))
    assert runtime.realtime["annie-b"].wake is None  # straight to full duplex
    assert runtime.realtime["annie-a"].wake is not None
    urls = {item.channel: item.url for item in runtime.playback_listeners["annie-b"]}
    assert "sam" not in urls and urls["visualllm"] == ROOM_ROOT + "/roomv3/reb_visualllm"
    assert runtime.room_observations("annie-b")["viseme"]["state"] == "disabled"
    assert runtime.actions.catalog_for("annie-b") is runtime.actions.catalog_for("annie-a")
    assert runtime.actions.allowed("annie-b") == BIG_ALLOWLIST

    robots = {item["robot_id"]: item for item in runtime.health()["robots"]}
    assert robots["annie-b"]["switches"] == {"wake": False, "aec": True, "mouth": False, "camera": True,
                                              "actions": list(BIG_ALLOWLIST)}
    assert robots["annie-b"]["head"] is None
    runtime.audio_devices["annie-b"].report({"type": "robot.head.active", "data": {
        "sender": "room_audio", "instance_id": "b-1", "head_id": "annie_b", "head_name": "B机器人",
        "address": "192.168.1.181", "active_for_ms": 4000}})
    robots = {item["robot_id"]: item for item in runtime.health()["robots"]}
    head = robots["annie-b"]["head"]
    assert (head["head_id"], head["head_name"], head["address"]) == ("annie_b", "B机器人", "192.168.1.181")
    assert robots["annie-a"]["head"] is None and robots["annie-small"]["head"] is None


def test_all_three_heads_look_through_the_one_livekit_stream(tmp_path):
    robots = shipped()
    with (ROOT / "config/runtime_defaults.toml").open("rb") as file:
        vision = tomllib.load(file)["vision"]
    robot_ids = [robot.robot_id for robot in robots]
    room_of = {robot.robot_id: robot.livekit_room_of for robot in robots if robot.livekit_room_of}
    livekit = vision_intent_options(vision, LIVEKIT_ENV, robot_ids, room_of)["livekit"]
    assert livekit["rooms"] == {"annie-a": "robot-test", "annie-b": "robot-test", "annie-small": "robot-test"}
    own = {**LIVEKIT_ENV, "ANNIE_EXHIBIT_LIVEKIT_ROOM_ANNIE_B": "robot-test-b"}  # a room of its own wins
    assert vision_intent_options(vision, own, robot_ids, room_of)["livekit"]["rooms"]["annie-b"] == "robot-test-b"

    options = looking()
    options.pop("camera_frames")
    runtime = shipped_runtime(tmp_path, "one-stream", vision_intent_enabled=True, livekit=livekit, **options)
    frames = runtime.camera_frames["annie-a"]
    assert isinstance(frames, LiveKitFrames) and frames.room_name == "robot-test"
    # Robots sharing a camera room share one subscription: one stream for the three heads.
    assert {robot_id: camera is frames for robot_id, camera in runtime.camera_frames.items()} == {
        "annie-a": True, "annie-b": True, "annie-small": True}
    assert runtime.realtime["annie-b"].camera_frames is frames
