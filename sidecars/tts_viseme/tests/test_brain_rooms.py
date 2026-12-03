"""The extra rooms follow the annie brain's mouth rooms (2026-12-03), without models or sockets."""

import unittest
from argparse import Namespace

from qwen_stream_room_g2pw import (
    BrainRooms, MAX_BRAIN_ROOMS, control_url, reconcile_rooms, room_of, serving_message,
)


def brain(on, off, sender="annie_brain"):
    return {"type": "viseme.rooms", "data": {"protocol_version": 1, "sender": sender,
                                             "instance_id": "brain-1", "on": on, "off": off}}


class BrainRoomsTests(unittest.TestCase):
    def test_the_control_channel_sits_on_project_a_server(self):
        args = Namespace(sam_url="ws://192.168.1.47:8090/robot/room/reb_sam", control_url=None)
        self.assertEqual(control_url(args), "ws://192.168.1.47:8090/robot/annie/reb_viseme")
        args.control_url = ""
        self.assertEqual(control_url(args), "")  # stop following the brain
        args.control_url = " ws://other:8090/robot/annie/reb_viseme "
        self.assertEqual(control_url(args), "ws://other:8090/robot/annie/reb_viseme")
        self.assertEqual(room_of("ws://h:8090/robot/roomv3/reb_sam"), "roomv3")

    def test_start_options_until_the_brain_names_its_rooms(self):
        plan = BrainRooms(["roomv2", "roomv3"], fixed=["room"])
        self.assertEqual(plan.wanted(), ["roomv2", "roomv3"])
        # 12-03 robots.toml: B (roomv3) and the small head (roomv4) have no mouth.
        self.assertTrue(plan.hear(brain(["roomv2"], ["roomv3", "roomv4"])))
        self.assertTrue(plan.changed.is_set())
        self.assertEqual(plan.wanted(), ["roomv2"])
        plan.changed.clear()
        self.assertFalse(plan.hear(brain(["roomv2"], ["roomv4", "roomv3"])))  # the same rooms again
        self.assertFalse(plan.changed.is_set())
        # A room the start options never named starts once the brain turns its mouth on.
        self.assertTrue(plan.hear(brain(["roomv2", "roomv4"], ["roomv3"])))
        self.assertEqual(plan.wanted(), ["roomv2", "roomv4"])
        # Project A's own room is never started or stopped here.
        self.assertTrue(plan.hear(brain(["room", "roomv2"], [])))
        self.assertEqual(plan.wanted(), ["roomv2", "roomv3"])

    def test_only_the_brains_valid_announcements_count(self):
        plan = BrainRooms(["roomv2", "roomv3"])
        for message in (
            brain(["roomv2"], ["roomv3"], sender="tts_viseme"),
            brain(["roomv2"], ["roomv2"]),  # on and off at once
            brain(["room/x"], []),
            brain("roomv2", []),
            brain([f"room{i}" for i in range(MAX_BRAIN_ROOMS + 1)], []),
            {"type": "viseme.rooms.serving", "data": {"rooms": ["roomv2"]}},
            {"type": "viseme.rooms", "data": None},
        ):
            self.assertFalse(plan.hear(message), message)
        self.assertEqual(plan.wanted(), ["roomv2", "roomv3"])
        self.assertFalse(plan.changed.is_set())

    def test_rooms_no_longer_wanted_stop_before_new_ones_start(self):
        calls = []
        running = {"roomv2": "g2", "roomv3": "g3"}
        started, stopped = reconcile_rooms(
            running, ["roomv2", "roomv4"],
            start=lambda room: calls.append(("start", room)) or f"g-{room}",
            stop=lambda group: calls.append(("stop", group)))
        self.assertEqual((started, stopped), (["roomv4"], ["roomv3"]))
        self.assertEqual(calls, [("stop", "g3"), ("start", "roomv4")])
        self.assertEqual(running, {"roomv2": "g2", "roomv4": "g-roomv4"})
        self.assertEqual(reconcile_rooms(running, ["roomv2", "roomv4"], None, None), ([], []))

    def test_the_service_says_which_rooms_it_really_serves(self):
        message = serving_message(("room", "roomv2", "room"), "ready")
        self.assertEqual(message["type"], "viseme.rooms.serving")
        self.assertEqual({key: message["data"][key] for key in ("sender", "status", "rooms")},
                         {"sender": "tts_viseme", "status": "ready", "rooms": ["room", "roomv2"]})


if __name__ == "__main__":
    unittest.main()
