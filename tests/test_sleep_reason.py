"""Why she sleeps reaches the 3D face: told to rest, told to be quiet, or nobody answered (2026-12-25)."""

import asyncio

import pytest
from annie_core import RobotConfig
from annie_runtime import HarborRuntime
from annie_runtime.presence import DialoguePresence

from tests.test_speech_expression_integration import FakeSocket, ready


class Stream:
    async def detected(self, pcm):
        return False


class Detector:
    def new_stream(self):
        return Stream()


def test_the_reason_follows_the_window():
    now = [0.0]
    presence = DialoguePresence(clock=lambda: now[0])
    assert presence.snapshot()["asleep_by"] is None, "since the start: nobody told her anything"
    presence.wake_detected()
    assert presence.snapshot()["asleep_by"] is None
    now[0] += 6
    assert presence.snapshot()["state"] == "SLEEP" and presence.asleep_by == "timeout"
    presence.wake_detected()
    presence.close()  # stop, session switch: no reason of its own
    assert presence.asleep_by is None
    presence.asleep_by = "told"
    presence.close()  # reconnecting while she sleeps
    assert presence.asleep_by == "told"
    presence.robot_spoke_first()
    assert presence.asleep_by is None


@pytest.mark.parametrize(("text", "manner"), [
    ("退下。", "told"), ("小安妮，你去睡觉吧", "told"), ("去休息吧", "told"), ("歇一会儿", "told"),
    ("别说了，去休息吧。", "told"), ("结束对话", "told"), ("", "told"), (None, "told"),
    ("闭嘴！", "hushed"), ("你你闭嘴，别说话了。", "hushed"), ("安静点", "hushed"),
    ("别讲了", "hushed"), ("不要再说了", "hushed"), ("别出声", "hushed"),
])
def test_quiet_is_not_the_same_as_go_to_sleep(text, manner):
    assert DialoguePresence.sleep_manner(text) == manner


def test_the_live_client_reports_it(tmp_path):
    async def run():
        runtime = HarborRuntime([RobotConfig("a", "r")], tmp_path / "db", realtime_key="fixture",
                                realtime_socket_factory=FakeSocket, wake_detector=Detector())
        await runtime.start()
        try:
            await ready(runtime)
            client = runtime.realtime["a"]

            def slept():
                event = [item for item in client.events if item["kind"] == "wakeword.sleep_command"][-1]
                wake = runtime.realtime_state("a")["wakeword"]
                assert wake["state"] == "SLEEP" and wake["asleep_by"] == event["manner"]
                return event["source"], event["manner"]

            client.wake.presence.wake_detected()
            await client.submit_text("闭嘴")
            assert slept() == ("text", "hushed")
            await client.submit_text("小安妮退下")  # already asleep: the newer words count
            assert slept() == ("text", "told")
            client.wake.presence.wake_detected()
            assert runtime.realtime_state("a")["wakeword"]["asleep_by"] is None
            client.transcript = "行了别说话了"  # her own tool call, after the goodbye
            await client._enter_sleep("tool", keep_playback=True)
            assert slept() == ("tool", "hushed")
        finally:
            await runtime.close()

    asyncio.run(run())
