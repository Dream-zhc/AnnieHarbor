"""annie-user-face sidecar: Room framing, head-pose signs and the face_user payload, without MediaPipe."""

import asyncio
import importlib.util
import math
from pathlib import Path
from types import SimpleNamespace

PATH = Path(__file__).resolve().parents[1] / "sidecars/annie-user-face/watch.py"
spec = importlib.util.spec_from_file_location("user_face_watch", PATH)
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def test_reb_vision_frames_raw_or_wrapped_and_nothing_else():
    assert watch.image_bytes(JPEG) == JPEG
    assert watch.image_bytes(bytearray(PNG)) == PNG
    wrapped = len(b"CAMERA").to_bytes(2, "big") + b"CAMERA" + JPEG
    assert watch.image_bytes(wrapped) == JPEG
    assert watch.image_bytes(b"\x00\x09MIC_AUDIO" + bytes(32)) is None
    assert watch.image_bytes(b"short") is None
    assert watch.image_bytes("text") is None


def rotation(pitch=0.0, yaw=0.0, roll=0.0):
    """Row-major 4x4 of R = Ry(yaw) · Rx(pitch) · Rz(roll) in MediaPipe's face frame (x right, y up,
    z towards the camera): Rx(+pitch) tilts the face's forward axis down, so looking down is positive."""
    def mul(a, b):
        return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    c, s = math.cos(pitch), math.sin(pitch)
    rx = [[1, 0, 0], [0, c, -s], [0, s, c]]
    c, s = math.cos(yaw), math.sin(yaw)
    ry = [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    c, s = math.cos(roll), math.sin(roll)
    rz = [[c, -s, 0], [s, c, 0], [0, 0, 1]]
    r = mul(mul(ry, rx), rz)
    return [r[0] + [0], r[1] + [0], r[2] + [0], [0, 0, 0, 1]]


def test_head_angles_round_trip_with_the_sign_conventions():
    for pitch, yaw, roll in ((0.2, 0, 0), (-0.15, 0, 0), (0, 0.3, 0), (0, 0, 0.1), (0.1, -0.2, 0.05)):
        got = watch.head_angles(rotation(pitch, yaw, roll))
        assert all(abs(a - b) < 1e-9 for a, b in zip(got, (pitch, yaw, roll))), (pitch, yaw, roll, got)


def test_features_keep_only_what_the_response_needs():
    points = [SimpleNamespace(x=x, y=y) for x, y in ((0.4, 0.3), (0.6, 0.3), (0.5, 0.62))]
    shapes = [SimpleNamespace(category_name=name, score=score) for name, score in (
        ("mouthSmileLeft", 0.7), ("mouthSmileRight", 0.5), ("cheekSquintLeft", 0.4), ("cheekSquintRight", 0.2),
        ("browInnerUp", 0.8), ("browOuterUpLeft", 0.3), ("browOuterUpRight", 0.5), ("jawOpen", 0.25),
        ("eyeBlinkLeft", 0.9))]
    face = watch.features(points, shapes, rotation(pitch=0.1))
    assert face["x"] == 0.5 and face["w"] == 0.2 and face["h"] == 0.32
    assert face["smile"] == 0.6 and face["cheek"] == 0.3 and face["jaw_open"] == 0.25
    assert face["brow_inner"] == 0.8 and face["brow_outer"] == 0.4 and face["brow_up"] == 0.8
    assert face["pitch"] == 0.1 and face["yaw"] == 0 and "eyeBlinkLeft" not in face
    assert watch.features(points, [], None)["pitch"] == 0


def test_only_the_newest_frame_waits_and_the_payload_names_its_room():
    async def run():
        latest = watch.Latest()
        latest.put(b"old", 1)
        latest.put(b"new", 2)
        assert latest.dropped == 1
        assert await latest.get() == (b"new", 2)
    asyncio.run(run())
    robot = SimpleNamespace(robot_id="annie-b", room_id="roomv3")
    payload = watch.event(robot, [{"w": 0.1}] * 5, 123, 12.34, 14.6)
    assert payload["type"] == "face_user" and payload["room_id"] == "roomv3" and payload["robot_id"] == "annie-b"
    assert len(payload["faces"]) == watch.MAX_FACES and payload["infer_ms"] == 12.3 and payload["frame_ms"] == 123
