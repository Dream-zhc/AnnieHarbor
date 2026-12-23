"""B (annie-b) is the third head, beside 大头 and 小头 (2026-12-03): its own Room roomv3 and board
192.168.1.181. Like the small head it has no wake word and no mouth and borrows the big head's
camera room, the one LiveKit stream there is; cloud AEC is kept off (2026-12-11). Its actions are
a table of its own: the 8 script ids its board takes from the cloud (config/action_scripts_b.json)."""

import asyncio
import tomllib

import pytest
from annie_adapters import load_robots
from annie_brain.action_catalog import load_action_catalog, resolve_action
from annie_adapters.livekit_frames import LiveKitFrames
from annie_runtime import HarborRuntime
from annie_runtime.__main__ import cloud_aec_robots, vision_intent_options

from tests.test_phase5 import FakeSocket
from tests.test_phase7_runtime import Publisher, ready
from tests.test_small_head_robot import BIG_ALLOWLIST, CATALOG, ROOM_ROOT, ROOT, room_server, started
from tests.test_vision_look_decision import looking

AEC_ON = {"ANNIE_CLOUD_AEC_ENABLED": "1"}
LIVEKIT_ENV = {"ANNIE_EXHIBIT_LIVEKIT_URL": "ws://192.168.1.13:7880",
               "ANNIE_EXHIBIT_LIVEKIT_API_KEY": "devkey",
               "ANNIE_EXHIBIT_LIVEKIT_API_SECRET": "lk-secret",
               "ANNIE_EXHIBIT_LIVEKIT_ROOM_ANNIE_A": "robot-test"}
B_CATALOG = ROOT / "config/action_scripts_b.json"
# What B's board takes from the cloud, in its order (embedded modules/motion/action_trigger_handler.py:
# SCRIPT_ID_TO_TAG and CATALOG_DURATION_MS): script_id -> duration_ms. Any other id it drops.
B_HEAD_ACTIONS = {
    "nod": 2200, "shake_head": 3700, "tilt_head_right": 1800, "tilt_head_left": 1800,
    "tuck_neck": 750, "fast_double_blink": 550, "wink_left": 520, "wink_right": 520,
}
B_NAMES = ["点头", "摇头", "往右歪头", "往左歪头", "缩脖子", "快速双眨", "左眼 Wink", "右眼 Wink"]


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
    assert switches == (False, False, False, True, "annie-a")
    assert (small.wake_enabled, small.aec_enabled, small.mouth_enabled, small.camera_enabled,
            small.livekit_room_of) == (False, True, False, True, "annie-a")
    # A table of its own (12-03), every enabled script in it allowed; the big head keeps the shared one.
    assert (b.action_catalog, b.actions) == ("action_scripts_b.json", ())
    assert (big.action_catalog, big.actions) == ("", ())
    # One robot per Room: three heads, three Rooms.
    assert sorted(robot.room_id for robot in robots.values()) == ["roomv2", "roomv3", "roomv4"]
    assert cloud_aec_robots(list(robots.values()), AEC_ON) == ("annie-a", "annie-small")
    assert cloud_aec_robots(list(robots.values()), {}) == ()


def test_b_listens_without_a_wake_word_or_mouth_in_roomv3_and_reports_its_own_board(tmp_path):
    runtime = shipped_runtime(tmp_path, "b-head", wake_detector=object(),
                              cloud_aec_robots=cloud_aec_robots(shipped(), AEC_ON))
    assert runtime.realtime["annie-b"].wake is None  # straight to full duplex
    assert runtime.realtime["annie-a"].wake is not None
    urls = {item.channel: item.url for item in runtime.playback_listeners["annie-b"]}
    assert "sam" not in urls and urls["visualllm"] == ROOM_ROOT + "/roomv3/reb_visualllm"
    assert runtime.room_observations("annie-b")["viseme"]["state"] == "disabled"
    assert runtime.actions.allowed("annie-b") == tuple(B_HEAD_ACTIONS)

    robots = {item["robot_id"]: item for item in runtime.health()["robots"]}
    assert robots["annie-b"]["switches"] == {"wake": False, "aec": False, "mouth": False, "camera": True,
                                              "actions": list(B_HEAD_ACTIONS)}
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


# ---- B's own action table (12-03): only what its board takes from the cloud ---------------
def test_bs_action_table_is_exactly_what_its_board_takes_from_the_cloud():
    table = load_action_catalog(B_CATALOG)
    assert list(table) == list(B_HEAD_ACTIONS)  # same ids, same order
    assert {script: entry["duration_ms"] for script, entry in table.items()} == B_HEAD_ACTIONS
    assert all(entry["enabled"] for entry in table.values())
    assert [entry["name"] for entry in table.values()] == B_NAMES
    # The board's own tags (shake, tilt, tilt_left, retract) are not what the cloud sends, and its
    # think_tilt / think_curious presets have no cloud script id yet: the board would drop all six.
    assert not {"shake", "tilt", "tilt_left", "retract", "think_tilt", "think_curious"} & set(table)


def test_b_runs_only_its_own_table(tmp_path):
    actions = shipped_runtime(tmp_path, "b-actions").actions
    b, big, small = (actions.catalog_for(robot_id) for robot_id in ("annie-b", "annie-a", "annie-small"))
    assert b is not big and b is not small
    assert actions.allowed("annie-b") == tuple(B_HEAD_ACTIONS)
    others = (set(big) | set(small)) - set(b)
    assert {"agree_micro_nod", "look_left", "listen_tilt", "surprise", "think_tilt", "think_curious",
            "cross_eyes", "smile", "tilt", "look_down"} <= others
    for script in others:
        assert script not in actions.allowed("annie-b")
        with pytest.raises(ValueError, match="unknown or disabled"):
            resolve_action(b, script)
    # tuck_neck is B's alone: neither other head ever gets it.
    assert "tuck_neck" not in big and "tuck_neck" not in small
    assert "tuck_neck" not in actions.allowed("annie-a") + actions.allowed("annie-small")


def test_bs_action_page_and_health_list_its_own_table(tmp_path):
    runtime = shipped_runtime(tmp_path, "b-view")
    runtime.store.migrate()
    view = asyncio.run(runtime.action_list("annie-b"))
    assert [item["id"] for item in view["actions"]] == list(B_HEAD_ACTIONS)
    assert [item["name"] for item in view["actions"]] == B_NAMES
    assert view["allowlist"] == list(B_HEAD_ACTIONS)
    assert runtime.health()["actions"]["robot_allowlists"]["annie-b"] == list(B_HEAD_ACTIONS)


def test_bs_prompt_and_action_tool_name_only_its_own_motions(tmp_path):
    async def run():
        for decision in (True, False):
            runtime = started(tmp_path / str(decision), decision=decision)
            await ready(runtime)
            try:
                session = runtime.realtime["annie-b"].socket.outbound[0]["session"]
                if decision:  # the runtime picks motions: the prompt names what she can do
                    line = session["instructions"][session["instructions"].index("【实体动作】"):]
                    assert line.split("只有：")[1].split("。")[0].split("、") == B_NAMES
                else:  # the model calls perform_action itself
                    tool = next(item["function"] for item in session["tools"]
                                if item["function"]["name"] == "perform_action")
                    assert tool["parameters"]["properties"]["script_id"]["enum"] == list(B_HEAD_ACTIONS)
                    assert "tuck_neck: 缓慢低头缩一下" in tool["description"]
                    assert "agree_micro_nod" not in tool["description"]
            finally:
                await runtime.close()
    asyncio.run(run())


@pytest.mark.parametrize(("text", "script"), [
    ("点个头", "nod"), ("摇摇头", "shake_head"), ("歪个头", "tilt_head_right"),
    ("往左歪一下头", "tilt_head_left"), ("缩一下脖子", "tuck_neck"), ("眨两下眼睛", "fast_double_blink"),
])
def test_b_does_the_motion_it_is_asked_for_under_its_own_script_id(tmp_path, text, script):
    async def run():
        runtime = started(tmp_path, decision=True)
        await ready(runtime)
        client = runtime.realtime["annie-b"]
        try:
            client._create_turn(text)
            await client.handle({"type": "response.created", "response": {"id": "r1"}},
                                client.robot.generation)
            await client.handle({"type": "response.text.delta", "response_id": "r1",
                                 "delta": "好嘞，看我的～"}, client.robot.generation)
            for _ in range(100):
                if any(event["kind"] == "action.auto" for event in client.events):
                    break
                await asyncio.sleep(.01)
            auto = next(event for event in client.events if event["kind"] == "action.auto")
            assert (auto["script"], auto["status"]) == (script, "awaiting_audio_anchor")
            assert client.decision.calls == []  # a named motion needs no model call
        finally:
            await runtime.close()
    asyncio.run(run())
