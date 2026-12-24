"""对方的脸：从同 Room 的 reb_vision 画面估计对方的表情和头姿，发 face_user 到 reb_sam。

3D 表情预览据此做共情回应（对方要笑时一起笑、皱眉时关切、点头时回应），眼睛按脸的大小估距离会聚。
只读画面、只发数字；不存图、不上传、不控制硬件。模型是 MediaPipe Face Landmarker（Apache-2.0），
输出 52 个 ARKit 风格的表情系数和头部变换矩阵。视觉端以后自己输出这些字段时，本旁路可以停掉。
"""

import argparse
import asyncio
import hashlib
import json
import logging
import math
import subprocess
import tempfile
import time
from pathlib import Path

from annie_adapters import decode_room_binary_frame, load_robots, load_room_server, parse_room_welcome

ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "var/models/face-landmarker/face_landmarker.task"
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/"
             "float16/1/face_landmarker.task")
MODEL_SHA256 = "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"
MAX_FACES = 3
EMPTY_EVERY_S = 0.5  # 画面里没人时也每 0.5 s 说一声，预览才知道人走了
log = logging.getLogger("annie-user-face")


def model_path():
    """Download once and check the digest every start, before MediaPipe reads it."""
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    if not MODEL.exists():
        (ROOT / "var/tmp").mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT / "var/tmp") as temp:
            path = Path(temp) / MODEL.name
            subprocess.run(["curl", "-fsSL", "--retry", "2", "--max-time", "180",
                            "--proto", "=https", MODEL_URL, "-o", str(path)], check=True)
            verify(path)
            path.replace(MODEL)
    else:
        verify(MODEL)
    return str(MODEL)


def verify(path):
    with path.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != MODEL_SHA256:
            raise ValueError(f"模型校验失败 {path}")


def image_bytes(frame):
    """reb_vision 是裸 JPEG/PNG，或 Room 二进制帧（2 字节类型名长度 + 类型名 + 图像）。"""
    def picture(data):
        return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"

    if not isinstance(frame, (bytes, bytearray)) or len(frame) < 8:
        return None
    if picture(frame):
        return bytes(frame)
    decoded = decode_room_binary_frame(bytes(frame))
    return decoded[1] if decoded and picture(decoded[1]) else None


def head_angles(matrix):
    """对方头姿（弧度）：低头为正、向画面左边转为正、向画面左边歪为正。`matrix` 是 4×4 行优先。

    MediaPipe 的人脸坐标 x 向右、y 向上、z 朝向摄像头；旋转部分按 Y（转头）·X（点头）·Z（歪头）分解。
    """
    r = [[float(matrix[row][col]) for col in range(3)] for row in range(3)]
    pitch = -math.asin(max(-1.0, min(1.0, r[1][2])))
    yaw = math.atan2(r[0][2], r[2][2])
    roll = math.atan2(r[1][0], r[1][1])
    return pitch, yaw, roll


def features(landmarks, blendshapes, matrix):
    """一张脸的框（0–1）、几项表情（0–1）和头姿（弧度），只保留回应要用的。"""
    xs = [point.x for point in landmarks]
    ys = [point.y for point in landmarks]
    x0, x1 = max(0.0, min(xs)), min(1.0, max(xs))
    y0, y1 = max(0.0, min(ys)), min(1.0, max(ys))
    score = {item.category_name: float(item.score) for item in blendshapes}

    def mean(*names):
        return sum(score.get(name, 0.0) for name in names) / len(names)

    pitch, yaw, roll = head_angles(matrix) if matrix is not None else (0.0, 0.0, 0.0)
    face = {
        "x": (x0 + x1) / 2, "y": (y0 + y1) / 2, "w": x1 - x0, "h": y1 - y0,
        "smile": mean("mouthSmileLeft", "mouthSmileRight"),
        "cheek": mean("cheekSquintLeft", "cheekSquintRight"),
        "jaw_open": score.get("jawOpen", 0.0),
        "brow_up": max(score.get("browInnerUp", 0.0), mean("browOuterUpLeft", "browOuterUpRight")),
        "brow_inner": score.get("browInnerUp", 0.0),
        "brow_outer": mean("browOuterUpLeft", "browOuterUpRight"),
        "brow_down": mean("browDownLeft", "browDownRight"),
        "frown": mean("mouthFrownLeft", "mouthFrownRight"),
        "eye_wide": mean("eyeWideLeft", "eyeWideRight"),
        "pitch": pitch, "yaw": yaw, "roll": roll,
    }
    return {key: round(value, 3) for key, value in face.items()}


class Watcher:
    """MediaPipe Face Landmarker in VIDEO mode: frames must come with increasing timestamps."""

    def __init__(self):
        import mediapipe as mp
        from mediapipe.tasks import python as tasks
        from mediapipe.tasks.python import vision

        self.mp = mp
        options = vision.FaceLandmarkerOptions(
            base_options=tasks.BaseOptions(model_asset_path=model_path()),
            running_mode=vision.RunningMode.VIDEO, num_faces=MAX_FACES,
            output_face_blendshapes=True, output_facial_transformation_matrixes=True)
        self.landmarker = vision.FaceLandmarker.create_from_options(options)
        self.last_ms = 0

    def decode(self, data):
        import cv2
        import numpy as np

        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        return None if image is None else cv2.cvtColor(image, cv2.COLOR_BGR2RGB)

    def faces(self, rgb, at_ms):
        stamp = max(self.last_ms + 1, int(at_ms))
        self.last_ms = stamp
        image = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb)
        result = self.landmarker.detect_for_video(image, stamp)
        matrices = result.facial_transformation_matrixes or []
        faces = [features(points, result.face_blendshapes[index] if result.face_blendshapes else [],
                          matrices[index] if index < len(matrices) else None)
                 for index, points in enumerate(result.face_landmarks)]
        return sorted(faces, key=lambda face: face["w"] * face["h"], reverse=True)


class Latest:
    """Only the newest picture waits; a slow model never builds up seconds of old frames."""

    def __init__(self):
        self.item = None
        self.ready = asyncio.Event()
        self.dropped = 0

    def put(self, data, at_ms):
        if self.item is not None:
            self.dropped += 1
        self.item = (data, at_ms)
        self.ready.set()

    async def get(self):
        await self.ready.wait()
        self.ready.clear()
        item, self.item = self.item, None
        return item


def event(robot, faces, at_ms, infer_ms, fps):
    return {"type": "face_user", "robot_id": robot.robot_id, "room_id": robot.room_id,
            "ts_ms": time.time_ns() // 1_000_000, "frame_ms": at_ms, "faces": faces[:MAX_FACES],
            "infer_ms": round(infer_ms, 1), "fps": round(fps, 1)}


async def analyse(robot, watcher, latest, send, max_fps):
    """Run the model on the newest frame at most `max_fps` times a second and send what it saw."""
    stamps, last_empty, gap = [], -math.inf, 1 / max_fps
    while True:
        data, at_ms = await latest.get()
        started = time.monotonic()
        rgb = await asyncio.to_thread(watcher.decode, data) if isinstance(data, bytes) else data
        if rgb is None:
            continue
        faces = await asyncio.to_thread(watcher.faces, rgb, at_ms)
        done = time.monotonic()
        stamps = [stamp for stamp in stamps if done - stamp < 1] + [done]
        if faces or done - last_empty >= EMPTY_EVERY_S:
            if not faces:
                last_empty = done
            await send(event(robot, faces, at_ms, (done - started) * 1000, len(stamps)))
        await asyncio.sleep(max(0.0, gap - (time.monotonic() - started)))


async def room_socket(config, robot, channel, subscribe):
    from websockets.asyncio.client import connect

    socket = await connect(config.url_for(robot.room_id, channel), proxy=None, open_timeout=5,
                           close_timeout=1, max_size=16 * 1024 * 1024)
    welcome = parse_room_welcome(json.loads(await asyncio.wait_for(socket.recv(), 5)))
    if welcome.room != robot.room_id or welcome.robot_id != config.channels[channel]:
        await socket.close()
        raise ValueError("Room/channel mismatch")
    if subscribe:
        await socket.send(json.dumps({"type": "SUBSCRIBE", "data": {"types": ["*"]}}))
    return socket


async def from_room(config, robot, watcher, max_fps):
    sam = await room_socket(config, robot, "sam", False)
    vision = await room_socket(config, robot, "vision", True)
    latest = Latest()

    async def send(payload):
        await asyncio.wait_for(sam.send(json.dumps(payload, separators=(",", ":"))), 0.5)

    async def receive():
        async for message in vision:
            data = image_bytes(message) if isinstance(message, (bytes, bytearray)) else None
            if data:
                latest.put(data, time.time_ns() // 1_000_000)

    async def drain():
        async for _ in sam:  # SAM echoes other publishers; never interpret them here.
            pass

    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(receive())
            tasks.create_task(drain())
            tasks.create_task(analyse(robot, watcher, latest, send, max_fps))
    finally:
        await vision.close()
        await sam.close()


async def from_capture(config, robot, watcher, source, max_fps, dry_run):
    """测试输入：本地视频文件或摄像头，按原速读帧，照常发到 reb_sam（--dry-run 只打印）。"""
    import cv2

    capture = cv2.VideoCapture(source)
    if not capture.isOpened():
        raise SystemExit(f"打不开 {source}")
    fps = capture.get(cv2.CAP_PROP_FPS) or 30
    sam = None if dry_run else await room_socket(config, robot, "sam", False)
    latest = Latest()

    async def send(payload):
        if sam is None:
            print(json.dumps(payload, ensure_ascii=False), flush=True)
        else:
            await asyncio.wait_for(sam.send(json.dumps(payload, separators=(",", ":"))), 0.5)

    async def read():
        start = time.monotonic()
        index = 0
        while True:
            ok, frame = await asyncio.to_thread(capture.read)
            if not ok:
                return
            index += 1
            if index == 1:
                log.info("capture started frame_ms=%d fps=%.1f", time.time_ns() // 1_000_000, fps)
            if isinstance(source, str):  # a file plays at its own pace
                await asyncio.sleep(max(0.0, start + index / fps - time.monotonic()))
            latest.put(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), time.time_ns() // 1_000_000)

    worker = asyncio.create_task(analyse(robot, watcher, latest, send, max_fps))
    try:
        await read()
        await asyncio.sleep(0.3)
    finally:
        worker.cancel()
        capture.release()
        if sam is not None:
            await sam.close()


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-dir", type=Path, default=ROOT / "config")
    parser.add_argument("--robot", required=True, help="这台机器人所在 Room 的 reb_vision / reb_sam")
    parser.add_argument("--video", help="测试：用视频文件代替 reb_vision")
    parser.add_argument("--camera", type=int, help="测试：用本机摄像头代替 reb_vision")
    parser.add_argument("--max-fps", type=float, default=15.0)
    parser.add_argument("--dry-run", action="store_true", help="只打印 face_user，不发到 Room")
    args = parser.parse_args()
    config = load_room_server(args.config_dir / "rooms.toml")
    robot = next((r for r in load_robots(args.config_dir / "robots.toml") if r.robot_id == args.robot), None)
    if robot is None:
        parser.error(f"配置里没有机器人 {args.robot}")
    watcher = Watcher()
    if args.video or args.camera is not None:
        await from_capture(config, robot, watcher, args.video or args.camera, args.max_fps, args.dry_run)
        return
    while True:
        try:
            await from_room(config, robot, watcher, args.max_fps)
        except Exception:
            log.exception("reb_vision disconnected room=%s", robot.room_id)
        await asyncio.sleep(config.reconnect_min_sec)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
