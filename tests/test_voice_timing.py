"""判停时序 (11-19): when the user's voice ended, against the provider's speech_stopped."""

import asyncio
import json
import logging
import time
from array import array

import pytest
from annie_runtime.audio_archive import AudioArchive
from annie_runtime.voice_timing import VoiceTiming, ms_between

from tests.test_wake_call_recovery import ready, runtime

LOUD = array("h", [8000, -8000] * 160).tobytes()
QUIET = array("h", [30, -30] * 160).tobytes()


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def feed(timing, clock, frames, start_t, archive=None, identity=None):
    """20 ms chunks sent back to back from start_t, numbered from sample 0."""
    sample = 0
    for index, pcm in enumerate(frames):
        clock.t = start_t + index * .02
        timing.sent(pcm, sample)
        if archive is not None:
            archive.heard(pcm, identity, sample)
        sample += len(pcm) // 2


def speech(timing, clock, start_t, **archive):
    """0.2 s room, 1.0 s voice (last voiced chunk at +1.18 s), 0.8 s room."""
    feed(timing, clock, [QUIET] * 10 + [LOUD] * 50 + [QUIET] * 40, start_t, **archive)


def fields(line):
    return dict(part.split("=", 1) for part in line.split()[1:])


def test_provider_offsets_map_back_to_the_moment_that_audio_left():
    clock = Clock(100.0)
    timing = VoiceTiming(clock=clock)
    speech(timing, clock, 100.0)
    assert timing.sent_at(0) == 100.0
    assert timing.sent_at(200) == pytest.approx(100.2)
    assert timing.sent_at(1990) == pytest.approx(101.98)
    assert timing.sent_at(2000) == pytest.approx(101.98)
    assert timing.sent_at(2001) is None
    for bad in (None, -1, 1.5, "200"):
        assert timing.sent_at(bad) is None
    timing.reset()
    assert timing.sent_at(0) is None


def test_the_local_ear_finds_where_the_voice_ended():
    clock = Clock(100.0)
    timing = VoiceTiming(clock=clock)
    speech(timing, clock, 100.0)
    assert timing.voice_end(100.0) == pytest.approx(101.18)
    assert timing.voice_end(101.5) is None
    assert timing.floor_dbfs() == pytest.approx(-60.8, abs=.2)
    assert ms_between(1.0, 1.25) == 250
    assert ms_between(None, 1.0) is None and ms_between(2.0, 1.0) is None


def test_each_utterance_is_logged_and_marked_beside_the_recording(tmp_path, caplog):
    async def run():
        rt = runtime(tmp_path)
        client = await ready(rt)
        try:
            now = time.monotonic()
            clock = Clock(now)
            client.voice_timing = timing = VoiceTiming(clock=clock)
            client.robot.audio_archive = archive = AudioArchive(tmp_path / "rec", "a")
            speech(timing, clock, now - 2.0, archive=archive, identity=client.robot.session_state())
            g = client.robot.generation
            with caplog.at_level(logging.INFO, logger="annie_runtime.realtime"):
                await client.handle({"type": "input_audio_buffer.speech_started",
                                     "item_id": "u1", "audio_start_ms": 180}, g)
                await client.handle({"type": "input_audio_buffer.speech_stopped",
                                     "item_id": "u1", "audio_end_ms": 1600}, g)
                await client.handle({"type": "conversation.item.input_audio_transcription.completed",
                                     "item_id": "u1", "transcript": "你好呀"}, g)
                await client.handle({"type": "input_audio_buffer.speech_started",
                                     "item_id": "u2", "audio_start_ms": 1700}, g)
                await client.handle({"type": "input_audio_buffer.speech_stopped", "item_id": "u2",
                                     "audio_end_ms": 1900, "reason": "turn_invalid"}, g)
            started, stopped, _, dropped = [record.getMessage() for record in caplog.records
                                            if record.getMessage().startswith("speech_vad ")]
            assert "event=started" in started and fields(started)["audio_start_ms"] == "180"
            assert int(fields(started)["start_lag_ms"]) == pytest.approx(1820, abs=80)
            assert fields(started)["aec"] == "off"
            values = fields(stopped)
            assert values["aec"] == "off" and values["aec_bypassed_pct"] == "None"
            assert values["invalid"] == "False" and values["speech_ms"] == "1420"
            assert (values["audio_start_ms"], values["audio_end_ms"]) == ("180", "1600")
            assert int(values["endpoint_ms"]) == pytest.approx(400, abs=80)
            assert int(values["voice_end_to_stopped_ms"]) == pytest.approx(820, abs=80)
            assert int(values["audio_end_after_voice_ms"]) == pytest.approx(420, abs=5)
            assert fields(dropped)["invalid"] == "True"
        finally:
            await rt.close()
        rows = [json.loads(line) for path in (tmp_path / "rec").rglob("*-marks.jsonl")
                for line in path.read_text().splitlines()]
        by_kind = {}
        for row in rows:
            by_kind.setdefault(row["kind"], []).append(row)
        first, second = by_kind["speech_started"]
        assert (first["heard_ms"], first["exact"], first["item_id"]) == (180, True, "u1")
        assert second["heard_ms"] == 1700
        first, second = by_kind["speech_stopped"]
        assert (first["heard_ms"], first["invalid"]) == (1600, False)
        assert (second["heard_ms"], second["invalid"], second["item_id"]) == (1900, True, "u2")
        assert by_kind["transcript.done"][0]["text"] == "你好呀"
        assert by_kind["turn.started"][0]["turn_id"] == by_kind["transcript.done"][0]["turn_id"]
    asyncio.run(run())


def test_without_a_recording_nothing_is_marked_and_the_log_still_comes(tmp_path, caplog):
    async def run():
        rt = runtime(tmp_path)
        client = await ready(rt)
        try:
            assert client.robot.audio_archive is None
            g = client.robot.generation
            with caplog.at_level(logging.INFO, logger="annie_runtime.realtime"):
                await client.handle({"type": "input_audio_buffer.speech_started", "item_id": "u1"}, g)
                await client.handle({"type": "input_audio_buffer.speech_stopped", "item_id": "u1"}, g)
            lines = [record.getMessage() for record in caplog.records
                     if record.getMessage().startswith("speech_vad ")]
            assert len(lines) == 2 and fields(lines[1])["speech_ms"] == "None"
        finally:
            await rt.close()
    asyncio.run(run())


def test_speech_vad_logs_active_aec_status_and_bypassed_share(tmp_path, caplog):
    from types import SimpleNamespace

    async def run():
        rt = runtime(tmp_path)
        client = await ready(rt)
        try:
            client.aec = SimpleNamespace(last_status="reference_aligned",
                                         stats={"bypassed": 10, "processed": 40})
            g = client.robot.generation
            with caplog.at_level(logging.INFO, logger="annie_runtime.realtime"):
                await client.handle({"type": "input_audio_buffer.speech_started",
                                     "item_id": "u2", "audio_start_ms": 0}, g)
                client.aec.last_status = "speaker_inactive"
                client.aec.stats["bypassed"] += 5
                client.aec.stats["processed"] += 15
                await client.handle({"type": "input_audio_buffer.speech_stopped",
                                     "item_id": "u2", "audio_end_ms": 400}, g)
            lines = [record.getMessage() for record in caplog.records
                     if record.getMessage().startswith("speech_vad ")]
            started = dict(part.split("=", 1) for part in lines[0].split()[1:])
            stopped = dict(part.split("=", 1) for part in lines[1].split()[1:])
            assert started["aec"] == "reference_aligned"
            assert stopped["aec"] == "speaker_inactive" and stopped["aec_bypassed_pct"] == "25"
        finally:
            await rt.close()
    asyncio.run(run())
