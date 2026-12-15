"""MaAI listening sidecar. Uses the real Room framing and no Torch installation."""

import asyncio
import importlib.util
import json
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / "sidecars/annie-maai/listen.py"
spec = importlib.util.spec_from_file_location("maai_listening", PATH)
bc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bc)
HEADER = b"\x00\x09MIC_AUDIO"


def test_activity_is_debounced_and_silent_probability_peaks_do_not_trigger():
    gate = bc.Candidates()
    assert not gate.update(0.10, 0.001)
    assert not gate.activity
    assert not gate.update(0.26, 0.001)
    assert gate.activity
    assert gate.update(0.4, 0)
    assert not gate.update(0.7, 0.003)
    for _ in range(3):
        assert not gate.update(0.1, 0)
    assert not gate.activity
    assert not gate.update(0.85, 0)
    assert not gate.update(0.82, 0.01)
    assert not gate.update(0.05, 0.01)
    assert gate.update(0.5, 0.01)


def test_disconnect_and_overflow_never_join_audio_or_mix_rooms():
    a, b = bc.Input(), bc.Input()
    a.receive(b"bad")
    a.receive(HEADER + b"x")
    a.receive(b"\x00\x09TTS_AUDIO" + bytes(bc.BLOCK))
    assert not a.rest and a.blocks.empty()
    a.receive(HEADER + bytes(640))
    a.reset()
    for _ in range(5):
        a.receive(HEADER + b"a" * 640)
    assert not a.rest and a.blocks.get_nowait()[-1] == b"a" * bc.BLOCK
    epoch = a.epoch
    for v in b"abc":
        a.receive(HEADER + bytes([v]) * bc.BLOCK)
    assert a.epoch > epoch and a.blocks.qsize() == 1
    assert a.blocks.get_nowait()[-1] == b"c" * bc.BLOCK
    assert b.blocks.empty() and not b.rest


def test_publish_only_small_state_drops_in_flight_results_after_disconnect():
    class Predictor:
        calls = 0

        def score(self, pcm, reset):
            assert reset
            self.calls += 1
            if self.calls == 1:
                loop.call_soon_threadsafe(reconnect)
            return (0.6 if self.calls == 1 else 0.12), 0.0

    class Sink:
        async def send(self, message):
            events.append(json.loads(message))
            ready.set()

    def reconnect():
        source.reset()
        source.receive(HEADER + bytes(bc.BLOCK))

    async def run():
        nonlocal loop
        loop = asyncio.get_running_loop()
        robot = bc.load_robots(bc.ROOT / "config/robots.toml")[0]
        source.receive(HEADER + bytes(bc.BLOCK))
        job = asyncio.create_task(bc.publish(robot, source, Predictor(), Sink()))
        try:
            await asyncio.wait_for(ready.wait(), 2)
        finally:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
        assert len(events) == 1
        e = events[0]
        assert set(e) == {"type", "room_id", "robot_id", "p_bc", "candidate", "activity",
                          "audio_end_ms", "infer_ms"}
        assert e["type"] == "face_backchannel" and not e["candidate"] and e["p_bc"] == 0.12
        assert (e["room_id"], e["robot_id"]) == (robot.room_id, robot.robot_id)

    loop, source, ready, events = None, bc.Input(), asyncio.Event(), []
    asyncio.run(run())


def test_wrong_model_digest_is_rejected_before_loading(tmp_path):
    path = tmp_path / "invalid.pt"
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="校验失败"):
        bc.verify(path, "0" * 64)
