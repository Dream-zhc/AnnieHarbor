"""Raw audio per robot and Chat (user 11-20: keep what is uploaded, so there is original sound)."""

import asyncio
import json
import wave
from datetime import date, datetime

import pytest
from annie_adapters import VERIFIED_MIC_FORMAT
from annie_runtime.audio_archive import AudioArchive

from tests.test_companion_speech import speech
from tests.test_wake_call_recovery import EchoSocket, HarborRuntime, RobotConfig, ready


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


IDENTITY = {"chat_id": "chat-abcdef123", "persona_id": "annie", "session_epoch": 1}


def frames(path):
    with wave.open(str(path)) as f:
        return f.getframerate(), f.getnframes()


def test_heard_and_said_line_up_and_a_new_chat_starts_new_files(tmp_path):
    clock = Clock()
    archive = AudioArchive(tmp_path, "annie-a", clock=clock,
                           now=lambda: datetime(2026, 11, 20, 14, 21, 35))
    for _ in range(50):  # 1 s she heard
        archive.heard(bytes(640), IDENTITY)
        clock.t += .02
    archive.said(bytes(48000), IDENTITY)  # 1 s she said, starting 1 s in
    archive.close()
    folder = tmp_path / "20261120" / "annie-a"
    assert frames(folder / "142135-chat-abc-heard.wav") == (16000, 16000)
    rate, said = frames(folder / "142135-chat-abc-said.wav")
    assert rate == 24000 and said == 24000 + 24000  # one second of silence, then her voice
    assert '"chat_id": "chat-abcdef123"' in (folder / "142135-chat-abc.json").read_text()

    archive = AudioArchive(tmp_path, "annie-a", clock=clock,
                           now=lambda: datetime(2026, 11, 20, 15, 0, 0))
    archive.heard(bytes(640), IDENTITY)
    archive.heard(bytes(640), {**IDENTITY, "chat_id": "chat-zz"})
    clock.t += 3600
    archive.heard(bytes(640), {**IDENTITY, "chat_id": "chat-zz"})  # long quiet: new files
    archive.close()
    assert len(list(folder.glob("150000-*-heard.wav"))) == 2


def test_a_failing_disk_never_reaches_the_conversation(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    archive = AudioArchive(blocker, "annie-a")  # a file where the folder should be
    archive.heard(bytes(640), IDENTITY)
    archive.said(bytes(960), IDENTITY)
    assert archive.failed and archive.files == {}


def test_only_old_day_folders_are_deleted(tmp_path):
    for name in ("20261110", "20261114", "20261120", "notes"):
        (tmp_path / name).mkdir()
    removed = AudioArchive.prune(tmp_path, 7, today=date(2026, 11, 20))
    assert sorted(removed) == ["20261110"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["20261114", "20261120", "notes"]


def test_what_she_says_is_archived_as_it_goes_to_the_room():
    class Archive:
        def __init__(self):
            self.said_bytes = 0

        def said(self, pcm, identity):
            self.said_bytes += len(pcm)

    async def run():
        output = speech(first_chars=2, min_chars=4, max_chars=30, first_wait_ms=5)
        output.robot.audio_archive = archive = Archive()
        try:
            identity = output.robot.session_state()
            await output.feed("turn", identity, "你好呀。")
            await output.finish("turn")
            await asyncio.wait_for(output.worker, 2)
            assert archive.said_bytes > 0 and archive.said_bytes == output.samples * 2
        finally:
            await output.close()
    asyncio.run(run())


def marks(folder):
    return [json.loads(line) for path in sorted(folder.glob("*-marks.jsonl"))
            for line in path.read_text().splitlines()]


def test_marks_place_provider_offsets_in_heard_wav_across_a_gap_and_the_wake_pre_roll(tmp_path):
    clock = Clock()
    archive = AudioArchive(tmp_path, "annie-a", clock=clock,
                           now=lambda: datetime(2026, 12, 7, 9, 0, 0))
    sample = 0
    for _ in range(50):  # 1 s live
        archive.heard(bytes(640), IDENTITY, sample)
        sample += 320
        clock.t += .02
    clock.t += 5  # asleep: nothing is sent, the file is padded when audio comes back
    for _ in range(50):  # the wake pre-roll: 1 s written at once
        archive.heard(bytes(640), IDENTITY, sample)
        sample += 320
    archive.mark("speech_started", 1500, item_id="u1")  # half a second into the pre-roll
    archive.mark("speech_started", 500)  # before the gap
    archive.mark("transcript.done", text="你好" * 200, turn_id=None)
    archive.mark("speech_stopped", 9000)  # audio that was never sent
    clock.t += 2  # a receipt while no audio flows sits at the clock, not at the last sample
    archive.mark("tts.playback.drained", source="speaker")
    archive.close()
    rows = marks(tmp_path / "20261207" / "annie-a")
    assert rows[0] == {"heard_ms": 6500, "kind": "speech_started", "exact": True, "item_id": "u1"}
    assert rows[1] == {"heard_ms": 500, "kind": "speech_started", "exact": True}
    assert rows[2]["heard_ms"] == 7000 and len(rows[2]["text"]) == 200 and "turn_id" not in rows[2]
    assert rows[3] == {"heard_ms": 7000, "kind": "speech_stopped", "exact": False}
    assert rows[4]["heard_ms"] == 8000 and rows[4]["source"] == "speaker"
    assert frames(tmp_path / "20261207" / "annie-a" / "090000-chat-abc-heard.wav") == (16000, 112000)


def test_a_new_provider_session_counts_from_zero_and_old_offsets_are_not_placed(tmp_path):
    archive = AudioArchive(tmp_path, "annie-a", clock=Clock(),
                           now=lambda: datetime(2026, 12, 7, 9, 0, 0))
    for sample in (0, 320, 640, 0, 320):  # the provider reconnected after three chunks
        archive.heard(bytes(640), IDENTITY, sample)
    archive.mark("speech_started", 20)
    archive.mark("speech_stopped", 55)  # only the old session reached 55 ms
    archive.close()
    first, second = marks(tmp_path / "20261207" / "annie-a")
    assert (first["heard_ms"], first["exact"]) == (80, True)
    assert second["exact"] is False


def test_nothing_is_recorded_below_the_free_space_floor_and_the_oldest_days_go_first(tmp_path):
    archive = AudioArchive(tmp_path, "annie-a", min_free_bytes=10, free=lambda: 9)
    archive.heard(bytes(640), IDENTITY)
    archive.mark("turn.started")
    assert archive.failed and not list(tmp_path.iterdir())

    for name in ("20261201", "20261203", "20261205", "20261207"):
        (tmp_path / name).mkdir()
    space = iter([5, 8, 12, 12])
    removed = AudioArchive.prune(tmp_path, 30, today=date(2026, 12, 7), min_free_bytes=10,
                                 free=lambda: next(space))
    assert removed == ["20261201", "20261203"]
    assert AudioArchive.prune(tmp_path, 30, today=date(2026, 12, 7), min_free_bytes=10,
                              free=lambda: 0) == ["20261205"]  # never today's


def test_a_bug_in_the_archive_stops_the_recording_not_the_caller(tmp_path):
    archive = AudioArchive(tmp_path, "annie-a")
    archive.heard(bytes(640), None)  # no identity
    assert archive.failed
    archive = AudioArchive(tmp_path, "annie-a")
    archive.heard(bytes(640), IDENTITY, 0)
    archive.marks.close()
    archive.mark("turn.started")  # a closed file
    assert archive.failed and archive.files == {}


def recording_runtime(tmp_path, **options):
    return HarborRuntime([RobotConfig("a", room_id="roomv2", listen_enabled=True)],
                         tmp_path / "w.db", realtime_key="fake",
                         realtime_socket_factory=EchoSocket, recording_dir=tmp_path / "rec",
                         **options)


def test_room_audio_reaches_the_recording_with_its_provider_offsets(tmp_path):
    async def run():
        rt = recording_runtime(tmp_path, recording_keep_days=30, recording_min_free_gb=0)
        client = await ready(rt)
        try:
            source = "room:roomv2:reb_mic"
            rt.bind_input_source(source, ["a"])
            rt.start_pcm_stream(source, VERIFIED_MIC_FORMAT)
            for _ in range(5):
                rt.ingest_pcm(source, b"\x00\x09MIC_AUDIO" + bytes([1, 0]) * 320)
            for _ in range(100):
                if client.frames_sent == 5:
                    break
                await asyncio.sleep(.01)
            await client.handle({"type": "input_audio_buffer.speech_started", "item_id": "u1",
                                 "audio_start_ms": 40}, client.robot.generation)
        finally:
            await rt.close()
    asyncio.run(run())
    folder = tmp_path / "rec"
    (heard,) = folder.rglob("*-heard.wav")
    assert frames(heard) == (16000, 1600)
    (row,) = [row for row in marks(heard.parent) if row["kind"] == "speech_started"]
    assert (row["heard_ms"], row["exact"], row["item_id"]) == (40, True, "u1")


def test_recording_options_are_checked_at_start(tmp_path):
    for options in ({"recording_keep_days": 0}, {"recording_min_free_gb": -1},
                    {"recording_min_free_gb": True}):
        with pytest.raises(ValueError):
            recording_runtime(tmp_path, **options)
