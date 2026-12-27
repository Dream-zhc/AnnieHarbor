"""How long each reply plays before her voice can be heard (12-24): measured and logged, never trimmed."""

import asyncio
import logging
from array import array
from base64 import b64decode

from tests.test_phase4b import FakePublisher, FakeTts
from tests.test_tts_failure_recovery import output_for
from tests.test_wake_call_recovery import ready, runtime

LOUD = array("h", [6000, -6000] * 240).tobytes()  # 20 ms at 24 kHz
HISS = array("h", [40, -40] * 240).tobytes()  # -58 dBFS: it plays, nobody hears it


def speaking(*packets):
    class Voice(FakeTts):
        async def send(self, message):
            if message["header"]["action"] == "finish-task":
                for pcm in packets:
                    await self.received.put(pcm)
                await self.received.put({"header": {"event": "task-finished",
                                                    "task_id": message["header"]["task_id"]}})
            else:
                await super().send(message)
    return Voice


def reply(*packets):
    async def run():
        publisher = FakePublisher()
        output, events = output_for(publisher=publisher, factory=speaking(*packets))
        try:
            await output.feed("t", output.robot.session_state(), "讲故事。")
            await output.finish("t")
            await asyncio.wait_for(output.worker, 2)
            sent = b"".join(b64decode(m["data"]["audio"]) for m in publisher.messages
                            if m["data"].get("audio"))
            return [f for kind, f in events if kind == "tts.voice_started"], output.snapshot(), sent
        finally:
            await output.close()
    return asyncio.run(run())


def test_the_silence_before_her_first_sound_is_measured_across_packets_and_kept():
    packets = HISS * 10, HISS * 6 + LOUD * 3, HISS * 20 + LOUD
    started, snapshot, sent = reply(*packets)
    assert [(e["turn_id"], e["lead_silence_ms"], e["voice"]) for e in started] == [("t", 320, "keep")]
    assert snapshot["lead_silence_ms"] == 320
    assert sent == b"".join(packets), "measuring must not change what is played"


def test_a_reply_that_starts_at_once_or_never_sounds():
    assert reply(LOUD * 2)[0][0]["lead_silence_ms"] == 0
    started, snapshot, _ = reply(HISS * 30)
    assert started == [] and snapshot["lead_silence_ms"] is None


def test_it_is_one_log_line_per_reply_without_any_dialogue(tmp_path, caplog):
    async def run():
        rt = runtime(tmp_path)
        client = await ready(rt)
        try:
            with caplog.at_level(logging.INFO, logger="annie_runtime.realtime"):
                client.publish("tts.voice_started", turn_id="t1", lead_silence_ms=640, voice="v")
        finally:
            await rt.close()
    asyncio.run(run())
    lines = [r.getMessage() for r in caplog.records if "tts_lead_silence" in r.getMessage()]
    assert lines == ["tts_lead_silence robot=a turn=t1 lead_silence_ms=640 voice=v"]
