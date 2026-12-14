"""Windows 表情旁路（sidecars/annie-face，2026-12-11）：听 reb_tts、按采样游标出表情帧、打断即停。"""

import asyncio
import base64
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
SIDECAR = ROOT / "sidecars/annie-face"


def sidecar():
    spec = importlib.util.spec_from_file_location("face_service", SIDECAR / "face_service.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


face = sidecar()


def tts(start, count, *, cid="turn-a", epoch=1, value=1000, **extra):
    pcm = np.full(count, value, "<i2").tobytes()
    return {"type": "tts", "data": {"conversation_id": cid, "stream_epoch": epoch, "start_sample": start,
                                    "end_sample": start + count, "format": "pcm_s16le", "sample_rate": 24000,
                                    "channels": 1, "audio": base64.b64encode(pcm).decode(), "seq": 1, **extra}}


def config(engine="lam", **chunk):
    path = SIDECAR / "config.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["robots"] = [{"robot_id": "annie-a", "room": "roomv2"}, {"robot_id": "annie-b", "room": "roomv3"}]
    data["engine"] = engine
    data[engine]["chunk"].update(chunk)
    return data


def service(tmp_path, engine="lam", **chunk):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config(engine, **chunk)), encoding="utf-8")
    return face.FaceService(face.load_config(path), clock=lambda: 10.0)


def test_shipped_config_listens_to_both_robots_and_rejects_bad_chunks(tmp_path):
    shipped = face.load_config(SIDECAR / "config.json")
    assert [(r["robot_id"], r["room"]) for r in shipped["robots"]] == [("annie-a", "roomv2"), ("annie-b", "roomv3")]
    assert shipped["engine"] == "a2f" and shipped["a2f"]["emotion"] == {}
    assert shipped["a2f"]["retarget"] == face.A2F_RETARGET
    assert shipped["a2f"]["jaw"] == face.A2F_JAW and shipped["a2f"]["seal"] == face.A2F_SEAL
    gains = face.multipliers(shipped["a2f"]["retarget"])
    assert gains[face.INDEX["mouthStretchLeft"]] == gains[face.INDEX["mouthStretchRight"]] == pytest.approx(0.4)
    assert gains[face.INDEX["eyeBlinkLeft"]] == 1
    assert shipped["chunk"] == {"min_s": 0.1, "max_s": 0.4, "lookahead_s": 0.0}
    assert shipped["a2f"]["a2e"] == {"enabled": True, "window_s": 0.7, "skip": 5}
    lam = face.load_config(_write(tmp_path, config()))
    assert lam["chunk"] == {"min_s": 0.3, "max_s": 1.0, "lookahead_s": 0.2}
    assert lam["lam"]["retarget"] == face.DEFAULT_RETARGET
    for bad in ({"min_s": 0.25}, {"min_s": 1.2, "max_s": 1.0}, {"max_s": 1.5, "lookahead_s": 0.5}):
        with pytest.raises(ValueError):
            face.load_config(_write(tmp_path, config(**bad)))
    for emotion in ({"happiness": 0.5}, {"joy": 1.5}):
        data = config("a2f")
        data["a2f"]["emotion"] = emotion
        with pytest.raises(ValueError):
            face.load_config(_write(tmp_path, data))
    for retarget in ({"smileWide": 2}, {"jawOpen": 5}):
        data = config("a2f")
        data["a2f"]["retarget"] = retarget
        with pytest.raises(ValueError):
            face.load_config(_write(tmp_path, data))
    data = config()
    data["engine"] = "nvidia"
    with pytest.raises(ValueError):
        face.load_config(_write(tmp_path, data))


def _write(tmp_path, data):
    path = tmp_path / "check.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_only_the_brains_tts_counts_and_stop_end_clear_are_told_apart():
    kind, key, start, pcm = face.tts_event(tts(4800, 2400))
    assert (kind, key, start, len(pcm)) == ("audio", ("turn-a", 1), 4800, 2400)
    assert face.tts_event({"type": "tts", "data": {"conversation_id": "turn-a", "stream_epoch": 1,
                                                   "start_sample": 9000, "stop": True}})[:3] == ("stop", ("turn-a", 1), 9000)
    end = face.tts_event({"type": "tts", "data": {"conversation_id": "turn-a", "stream_epoch": 1,
                                                  "start_sample": 9000, "audio": "", "stream_final": True}})
    assert end[0] == "end" and end[3] is None
    assert face.tts_event({"type": "tts.playback.clear", "data": {"conversation_id": "turn-a",
                                                                   "stream_epoch": 1}})[:2] == ("clear", ("turn-a", 1))
    assert face.tts_event(tts(0, 2400, sample_rate=22050)) is None  # not her 24 kHz stream
    assert face.tts_event({"type": "mouth_script", "data": {}}) is None
    assert face.tts_event({"type": "tts", "data": {"conversation_id": "", "stream_epoch": 1}}) is None


def test_chunks_follow_the_sample_cursor_and_keep_look_ahead(tmp_path):
    svc = service(tmp_path)
    svc.on_tts("roomv2", tts(0, 4800))
    svc.on_tts("roomv2", tts(4800, 4800))
    assert svc.next_job() is None  # 0.4 s: not yet 0.3 s plus 0.2 s look-ahead
    svc.on_tts("roomv2", tts(9600, 4800))
    job = svc.next_job()
    room, stream, start, audio, look, last, _ready = job
    assert (room, start, len(audio), len(look), last) == ("roomv2", 0, 9600, 4800, False)
    assert stream.next_sample == 9600 and len(stream.pending) == 4800  # the look-ahead stays for the next chunk
    assert svc.next_job() is None  # 0.2 s left: not enough for 0.3 s plus look-ahead
    svc.on_tts("roomv2", {"type": "tts", "data": {"conversation_id": "turn-a", "stream_epoch": 1,
                                                  "start_sample": 14400, "audio": "", "stream_final": True}})
    stream.busy = False
    room, stream, start, audio, look, last, _ready = svc.next_job()
    assert (start, len(audio), last) == (9600, 4800, True) and not look.any()  # silence after her last word


def test_the_last_chunk_is_padded_to_whole_frames(tmp_path):
    svc = service(tmp_path)
    svc.on_tts("roomv2", tts(0, 3000, stream_final=True))
    *_rest, audio, look, last, _ready = svc.next_job()
    assert (len(audio), len(look), last) == (4800, 4800, True)


def test_stop_closes_the_reply_and_an_answer_in_flight_is_dropped(tmp_path):
    svc = service(tmp_path)
    svc.on_tts("roomv2", tts(0, 24000))
    job = svc.next_job()
    out = svc.on_tts("roomv2", {"type": "tts", "data": {"conversation_id": "turn-a", "stream_epoch": 1,
                                                        "start_sample": 6000, "stop": True}})
    assert out == [{"type": "face_stop", "robot_id": "annie-a", "conversation_id": "turn-a",
                    "stream_epoch": 1, "reason": "stop", "at_sample": 6000}]
    frames = np.zeros((len(job[3]) // 800, 52), np.float32)
    assert svc.finish(job, frames, {}, 5) is None
    assert svc.on_tts("roomv2", {"type": "tts.playback.clear", "data": {}}) == []  # nothing left to stop


def test_a_new_reply_replaces_the_old_one_but_a_late_end_marker_does_not(tmp_path):
    svc = service(tmp_path)
    svc.on_tts("roomv2", tts(0, 4800, cid="turn-a"))
    out = svc.on_tts("roomv2", tts(0, 4800, cid="turn-b"))
    assert [(m["type"], m["conversation_id"], m["reason"]) for m in out] == [("face_stop", "turn-a", "replaced")]
    late_end = {"type": "tts", "data": {"conversation_id": "turn-a", "stream_epoch": 1, "start_sample": 4800,
                                        "audio": "", "stream_final": True}}
    assert svc.on_tts("roomv2", late_end) == []
    assert svc.streams["roomv2"].key == ("turn-b", 1) and not svc.streams["roomv2"].final
    svc.on_tts("roomv3", tts(0, 4800, cid="turn-b"))  # robot B's reply of the same id is its own
    assert svc.streams["roomv3"].key == ("turn-b", 1) and not svc.streams["roomv2"].closed


def test_small_holes_are_silence_and_big_ones_restart_the_reply(tmp_path):
    svc = service(tmp_path)
    svc.on_tts("roomv2", tts(0, 2400))
    svc.on_tts("roomv2", tts(4800, 2400))
    stream = svc.streams["roomv2"]
    assert stream.received == 7200 and not stream.pending[2400:4800].any()
    svc.on_tts("roomv2", tts(7200 - 1200, 2400))  # overlap: only the new half is kept
    assert stream.received == 8400
    out = svc.on_tts("roomv2", tts(8400 + 24000 * 4, 2400))
    assert out[0]["reason"] == "replaced" and svc.streams["roomv2"].next_sample == 8400 + 24000 * 4


def test_frames_carry_the_cursor_in_arkit52_bytes_and_their_latency(tmp_path):
    svc = service(tmp_path)
    svc.on_tts("roomv2", tts(0, 12000), now=9.7)  # 0.3 s of frames plus 0.2 s look-ahead
    job = svc.next_job(now=9.7)
    frames = np.linspace(0, 1, (len(job[3]) // 800) * 52, dtype=np.float32).reshape(-1, 52)
    message = svc.finish(job, frames, {"n": 1}, 21, now=9.8)
    assert {k: message[k] for k in ("type", "robot_id", "conversation_id", "stream_epoch", "seq",
                                    "start_sample", "sample_rate", "fps", "frame_count", "layout",
                                    "encoding", "final", "latency_ms", "infer_ms")} == {
        "type": "face_frames", "robot_id": "annie-a", "conversation_id": "turn-a", "stream_epoch": 1,
        "seq": 1, "start_sample": 0, "sample_rate": 24000, "fps": 30, "frame_count": 9, "layout": "arkit52",
        "encoding": "u8", "final": False, "latency_ms": 100, "infer_ms": 21}
    raw = base64.b64decode(message["weights"])
    assert len(raw) == 9 * 52 and raw[0] == 0 and raw[-1] == 255
    health = svc.health_message("roomv2")
    assert health["names"][24] == "jawOpen" and len(health["names"]) == 52 and health["chunks"] == 1


def test_lam_mouth_opening_moves_to_the_jaw():
    frames = np.zeros((2, 52), np.float32)
    frames[0, face.INDEX["mouthLowerDownLeft"]] = frames[0, face.INDEX["mouthLowerDownRight"]] = 0.6
    frames[0, face.INDEX["mouthShrugUpper"]] = 0.8
    frames[1, face.INDEX["jawOpen"]] = 0.9
    out = face.standardize(frames, face.DEFAULT_RETARGET)
    assert out[0, face.INDEX["jawOpen"]] == pytest.approx(0.55 * 0.6 + 0.15 * 0.8)
    assert out[0, face.INDEX["mouthLowerDownLeft"]] == pytest.approx(0.27)
    assert out[0, face.INDEX["mouthShrugUpper"]] == pytest.approx(0.16)
    assert out[1, face.INDEX["jawOpen"]] == pytest.approx(0.9) and out.max() <= 1


def test_the_worker_streams_a_whole_reply_in_order(tmp_path):
    class Engine:
        device = "fake"

        def infer(self, audio, lookahead, state):
            count = (state or 0) + 1
            return np.full((len(audio) // 800, 52), 0.5, np.float32), count

    async def scenario():
        svc = service(tmp_path)
        svc.engine_factory = Engine
        sent = []

        async def publish(room, message):
            sent.append((room, message))

        svc.publish = publish
        worker = asyncio.create_task(svc.work())
        for start in range(0, 24000 * 2, 4800):
            svc.on_tts("roomv2", tts(start, 4800))
            await asyncio.sleep(0)
        svc.on_tts("roomv2", {"type": "tts", "data": {"conversation_id": "turn-a", "stream_epoch": 1,
                                                      "start_sample": 48000, "audio": "", "stream_final": True}})
        for _ in range(50):
            await asyncio.sleep(0.01)
            if sent and sent[-1][1].get("final"):
                break
        worker.cancel()
        return svc, sent

    svc, sent = asyncio.run(scenario())
    frames = [m for _room, m in sent if m["type"] == "face_frames"]
    cursor = 0
    for message in frames:
        assert message["start_sample"] == cursor
        cursor += message["frame_count"] * 800
    assert cursor == 48000 and frames[-1]["final"] is True and svc.status == "ready"
    assert [m["seq"] for m in frames] == list(range(1, len(frames) + 1))


def test_the_resampler_keeps_speech_drops_aliases_and_has_no_seams_between_chunks():
    t = np.arange(24000) / 24000
    speech, alias = np.sin(2 * np.pi * 1000 * t), np.sin(2 * np.pi * 10000 * t)  # 10 kHz: above 8 kHz
    out = face.resample_24k_to_16k(speech.astype(np.float32))
    assert len(out) == 16000
    expected = np.sin(2 * np.pi * 1000 * np.arange(16000) / 16000)
    assert np.abs(out[200:-200] - expected[200:-200]).max() < 0.01
    assert np.abs(face.resample_24k_to_16k(alias.astype(np.float32))[200:-200]).max() < 0.01

    rng = np.random.default_rng(7)
    audio = rng.standard_normal(24000).astype(np.float32) * 0.1
    resampler, out = face.Resampler(), []
    for start, end in ((0, 2400), (2400, 2400), (2400, 9600), (9600, 21000), (21000, 23999)):
        out.append(resampler.push(audio[start:end]))
    out.append(resampler.push(audio[23999:], last=True))
    joined = np.concatenate(out)
    assert len(joined) == 16000
    whole = face.resample_24k_to_16k(audio)
    assert np.abs(joined[100:-100] - whole[100:-100]).max() < 1e-5


def test_a_streaming_engine_answers_with_the_frames_it_has(tmp_path):
    """Audio2Face-3D needs 0.26 s after a frame: frames lag the chunks and the last ones come at the end."""
    class Engine:
        device = "fake"
        streaming = True

        def infer(self, audio, lookahead, state, last=False, track=0):
            state = state or {"heard": 0, "sent": 0, "tracks": set()}
            state["heard"] += len(audio)
            state["tracks"].add(track)
            ready = state["heard"] // 800 if last else max(0, (state["heard"] - 6240) // 800)
            frames = np.full((ready - state["sent"], 52), 0.5, np.float32)
            offset, state["sent"] = state["sent"] * 800, ready
            return frames, state, offset

    async def scenario():
        svc = service(tmp_path, "a2f")
        svc.engine_factory = Engine
        sent = []

        async def publish(room, message):
            sent.append((room, message))

        svc.publish = publish
        worker = asyncio.create_task(svc.work())
        for start in range(24000, 24000 + 36000, 2400):  # a reply whose cursor starts at 1 s
            svc.on_tts("roomv3", tts(start, 2400))
            await asyncio.sleep(0.005)
        svc.on_tts("roomv3", {"type": "tts", "data": {"conversation_id": "turn-a", "stream_epoch": 1,
                                                      "start_sample": 60000, "audio": "", "stream_final": True}})
        for _ in range(50):
            await asyncio.sleep(0.01)
            if sent and sent[-1][1].get("final"):
                break
        worker.cancel()
        return svc, sent

    svc, sent = asyncio.run(scenario())
    frames = [m for room, m in sent if m["type"] == "face_frames" and room == "roomv3"]
    cursor = 24000
    for message in frames:
        assert message["start_sample"] == cursor and message["frame_count"] > 0
        assert message["engine"] == "a2f" and message["robot_id"] == "annie-b"
        cursor += message["frame_count"] * 800
    assert cursor == 60000 and frames[-1]["final"] is True
    assert [m["seq"] for m in frames] == list(range(1, len(frames) + 1))
    assert svc.streams["roomv3"].state["tracks"] == {1}  # annie-b's own track


class FakeBridge:
    """The a2f-bridge side of the pipe: answers come from a script, commands are recorded."""

    def __init__(self, answers):
        import io

        self.stdout = io.BytesIO(b"".join(answers))
        self.stdin = io.BytesIO()

    def poll(self):
        return None


def bridge_frame(track, timestamp, weights):
    import struct

    values = np.asarray(weights, "<f4")
    return b"F" + struct.pack("<IqI", track, timestamp, len(values)) + values.tobytes()


def test_the_a2f_engine_reads_frames_by_timestamp_into_our_layout():
    import struct

    engine = object.__new__(face.A2fEngine)
    poses = ["eyeBlinkLeft", *[n for n in face.ARKIT_NAMES if n != "eyeBlinkLeft"]]  # NVIDIA's order differs
    engine.order = np.array([poses.index(n) for n in face.ARKIT_NAMES])
    engine.settings = {"retarget": {}, "jaw": {"gain": 2.0, "max": 1.0}, "seal": face.A2F_SEAL}
    engine.generation = 1
    engine.heard = {}
    first = np.zeros(52, np.float32)
    first[0] = 0.75  # eyeBlinkLeft in NVIDIA's order
    k = lambda track: b"K" + struct.pack("<I", track)  # noqa: E731
    heard = np.zeros(10, np.float32)
    heard[face.EMOTIONS.index("joy")], heard[face.EMOTIONS.index("amazement")] = 0.62, 0.15
    emotion = b"S" + struct.pack("<IqI", 1, 3200, 10) + heard.astype("<f4").tobytes()
    engine.proc = FakeBridge([k(1),  # R
                              emotion, bridge_frame(1, 0, first), bridge_frame(1, 533, np.full(52, 0.25)),
                              bridge_frame(1, 1600, np.full(52, 2.0)), k(1)])  # frame 2 is missing
    frames, state, offset = engine.infer(np.zeros(4800, np.float32), None, None, track=1)
    assert offset == 0 and frames.shape == (4, 52) and state["next"] == 4
    assert frames[0, face.INDEX["eyeBlinkLeft"]] == pytest.approx(0.75)
    assert frames[2].tolist() == frames[1].tolist()  # a hole repeats the frame before it
    assert frames[1, face.INDEX["mouthFunnel"]] == pytest.approx(0.25)
    assert frames[1, face.INDEX["jawOpen"]] == pytest.approx(0.5)  # retargeted: 0.25 x 2
    assert frames[3].max() == 1.0  # clipped
    assert engine.emotion(1) == {"joy": 0.62, "amazement": 0.15} and engine.emotion(0) is None
    sent = engine.proc.stdin.getvalue()
    assert sent[:5] == b"R" + struct.pack("<I", 1) and sent[5:6] == b"A"
    (count,) = struct.unpack("<I", sent[10:14])
    assert count == len(sent[14:]) // 4 and 3100 <= count <= 3200  # 0.3 s at 16 kHz, minus held context


def test_a2f_mapping_seals_b_p_m_keeps_open_vowels_and_caps_the_jaw():
    """Claire closes b/p/m by pressing and rolling her lips over a jaw left slightly open; an ARKit head
    only closes the mouth when mouthClose follows jawOpen."""
    settings = {"retarget": dict(face.A2F_RETARGET), "jaw": dict(face.A2F_JAW), "seal": dict(face.A2F_SEAL)}
    frames = np.zeros((4, 52), np.float32)
    idx = face.INDEX
    frames[0, [idx["jawOpen"], idx["mouthPressLeft"], idx["mouthPressRight"], idx["mouthRollLower"]]] = 0.11, 0.52, 0.52, 0.47  # "m"
    frames[1, [idx["jawOpen"], idx["mouthPressLeft"], idx["mouthPressRight"], idx["mouthRollLower"]]] = 0.40, 0.22, 0.22, 0.22  # "a"
    frames[2, [idx["jawOpen"], idx["mouthStretchLeft"]]] = 0.70, 1.0  # wide open: capped
    frames[3, [idx["jawOpen"], idx["mouthClose"]]] = 0.05, 0.30  # Claire's mouthClose above her jaw
    out = face.a2f_mapping(frames, settings)
    opening = out[:, idx["jawOpen"]] - out[:, idx["mouthClose"]]
    assert opening[0] == pytest.approx(0) and out[0, idx["jawOpen"]] > 0.15
    assert opening[1] == pytest.approx(0.64)  # 0.40 x 1.6, lips apart
    assert out[2, idx["jawOpen"]] == pytest.approx(0.85) and out[2, idx["mouthStretchLeft"]] == pytest.approx(0.4)
    assert out[3, idx["mouthClose"]] <= out[3, idx["jawOpen"]]


def test_stop_after_inference_finished_reaches_a_still_playing_speaker_once(tmp_path):
    svc = service(tmp_path, engine="a2f")
    svc.on_tts("roomv2", tts(0, 4800, stream_final=True))
    job = svc.next_job()
    assert svc.finish(job, np.zeros((6, 52)), {}, 8)["final"]
    stop = tts(4800, 0, stop=True)
    assert svc.on_tts("roomv2", stop)[0]["type"] == "face_stop"
    assert svc.on_tts("roomv2", stop) == []


def test_real_engine_initialization_and_timed_emotion_labels(tmp_path, monkeypatch):
    from collections import deque

    monkeypatch.setattr(face, "HERE", tmp_path)
    (tmp_path / "a2f").mkdir()
    (tmp_path / "a2f/paths.json").write_text(json.dumps({
        "model": str(tmp_path / "model.json"), "a2e": "emotion.json", "bridge": "bridge", "path": [],
    }))
    np.savez(tmp_path / "bs_skin.npz", poseNames=face.ARKIT_NAMES)
    monkeypatch.setattr(face.A2fEngine, "start", lambda self: setattr(self, "with_emotion", True))
    monkeypatch.setattr(face.A2fEngine, "infer", lambda *args, **kwargs: ([], None, 0))
    svc = service(tmp_path, engine="a2f", max_s=0.5)
    svc.engine = engine = face.A2fEngine(svc.config)
    heard = np.zeros(10, np.float32)
    heard[face.EMOTIONS.index("joy")] = 0.62
    engine.heard[0] = deque([(3200, heard), (6400, heard * 0)])
    assert engine.emotion(0, 3199) is None
    assert engine.emotion(0, 3200) == {"joy": 0.62}
    assert engine.emotion_fields(1, 0, 15) == {}
    assert engine.emotion_fields(0, 4800, 6) == {"emotion": {"joy": 0.62}}
    svc.on_tts("roomv2", tts(24000, 12000))
    message = svc.finish(svc.next_job(), np.zeros((15, 52)), {}, 15, offset=0)
    assert "emotion" not in message
    assert message["emotion_changes"] == [[6, {"joy": 0.62}], [12, {}]]


def test_tts_smile_softens_automatic_brow_tension_without_changing_lips():
    settings = face.load_config(SIDECAR / "config.json")["a2f"]
    frames = np.zeros((2, 52), np.float32)
    frames[:, face.INDEX["browDownLeft"]] = 0.5
    frames[:, face.INDEX["jawOpen"]] = 0.15
    frames[:, face.INDEX["mouthRollLower"]] = 0.85
    frames[1, face.INDEX["mouthSmileLeft"]] = 0.8
    out = face.a2f_mapping(frames, settings)
    assert 0 < out[1, face.INDEX["browDownLeft"]] < out[0, face.INDEX["browDownLeft"]] < 0.3
    assert np.allclose(out[:, face.INDEX["jawOpen"]], out[:, face.INDEX["mouthClose"]])


def test_leading_digital_silence_stays_neutral_without_moving_the_audio_clock(tmp_path):
    from collections import deque

    svc = service(tmp_path, "a2f")
    engine = svc.engine = object.__new__(face.A2fEngine)
    engine.with_emotion = True
    sad = np.zeros(10, np.float32)
    sad[face.EMOTIONS.index("sadness")] = 0.2
    engine.heard = {0: deque([(0, sad)])}
    svc.on_tts("roomv2", tts(24000, 9600, value=4))
    frames = np.full((12, 52), 0.3, np.float32)
    first = svc.finish(svc.next_job(), frames, {}, 7, offset=0)
    assert first["start_sample"] == 24000 and first["frame_count"] == 12
    assert not any(base64.b64decode(first["weights"])) and "emotion" not in first
    svc.on_tts("roomv2", tts(33600, 4800, value=0))
    svc.on_tts("roomv2", tts(38400, 4800))
    second = svc.finish(svc.next_job(), frames, {}, 7, offset=9600)
    assert second["start_sample"] == 33600 and second["frame_count"] == 12
    data = base64.b64decode(second["weights"])
    assert not any(data[:4 * 52]) and any(data[4 * 52:])
    assert second["emotion_changes"] == [[4, {"sadness": 0.2}]]


def test_face_preview_idle_patrol_switch_from_runtime_defaults_and_health(tmp_path):
    import tomllib
    from annie_core import RobotConfig
    from annie_runtime import HarborRuntime

    defaults = tomllib.loads((ROOT / "config/runtime_defaults.toml").read_text(encoding="utf-8"))
    assert defaults["face_preview"]["idle_patrol"] is True
    cfg = [RobotConfig(robot_id="annie-a", room_id="roomv2", enabled=True)]
    rt_on = HarborRuntime(cfg, tmp_path / "on.db", face_idle_patrol_enabled=True)
    rt_off = HarborRuntime(cfg, tmp_path / "off.db", face_idle_patrol_enabled=False)
    assert rt_on.health()["face_preview"] == {"idle_patrol": True}
    assert rt_off.health()["face_preview"] == {"idle_patrol": False}
