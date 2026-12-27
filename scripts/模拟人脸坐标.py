# /// script
# requires-python = ">=3.11"
# dependencies = ["opencv-python>=4.10,<6", "websockets>=15,<17"]
# ///
"""用你自己的摄像头冒充嵌入式：找到脸，按嵌入式的格式把坐标发到 Room，网页里的 3D 脸就会看着你。

  uv run scripts/模拟人脸坐标.py                 发到 roomv3；工作台选 annie-b，打开“表情预览”
  uv run scripts/模拟人脸坐标.py --fake          不用摄像头，发一张自己走来走去的假脸，先看链路通不通
  uv run scripts/模拟人脸坐标.py --camera 1      换一个摄像头，也可以写视频文件
  uv run scripts/模拟人脸坐标.py --room roomv2   换一个机器人（annie-a）

画面只在本机找脸，不保存、不上传，发出去的只有坐标。按 q 或 Esc 退出。
消息格式见 docs/规范/人脸坐标协议.md。人脸检测用 YuNet（MIT，scripts/yunet）。
"""

import argparse
import json
import math
import platform
import signal
import threading
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "scripts/yunet/face_detection_yunet_2023mar.onnx"
FIND_WIDTH = 640  # 缩到这么宽再找脸：三米外还认得出，一帧几毫秒


def room_url(room):
    config = tomllib.loads((ROOT / "config/rooms.toml").read_text("utf-8"))
    return f"{config['server']['room_root'].rstrip('/')}/{room}/{config['rooms']['facecoord']}"


def message(face, width, height, name="未知"):
    """和嵌入式发的一样；from、room 由 Room 服务补上。没看见脸时不带 bbox。"""
    body = {"type": "vision.perception", "kind": "face", "source": "local", "detected": face is not None}
    if face is not None:
        x, y, w, h = map(float, face)
        body["bbox"] = {"x1": x, "y1": y, "x2": x + w, "y2": y + h}
    return {**body, "frame": {"width": width, "height": height}, "ts": time.time_ns() // 1_000_000, "name": name}


def pick(faces, last=None):
    """看最大的那张脸；两个人差不多近时盯住原来那位，不来回换。"""
    def weight(face):
        x, y, w, h = face
        same = last is not None and math.hypot(x + w / 2 - last[0] - last[2] / 2,
                                               y + h / 2 - last[1] - last[3] / 2) < last[2]
        return w * h * (1.6 if same else 1)
    return max(faces, key=weight, default=None)


class Sender(threading.Thread):
    """只发最新的一帧，断了自己重连，不攒旧的。"""

    def __init__(self, url):
        super().__init__(daemon=True)
        self.url, self.state, self.sent, self.others = url, "正在连接", 0, False
        self._latest, self._fresh, self._closing = None, threading.Event(), threading.Event()

    def put(self, body):
        self._latest = body
        self._fresh.set()

    def close(self):
        self._closing.set()
        self.join(3)

    def run(self):
        from websockets.sync.client import connect

        wait = 1
        while not self._closing.is_set():
            try:
                with connect(self.url, open_timeout=4, close_timeout=1, proxy=None) as ws:
                    hello = json.loads(ws.recv(timeout=4))
                    if hello.get("type") != "WELCOME" or hello.get("ok") is not True:
                        raise ConnectionError(f"Room 没有放行：{hello}")
                    ws.send(json.dumps({"type": "SUBSCRIBE", "data": {"types": ["*"]}}))
                    self.state, wait = "已连接", 1
                    while self._step(ws, hello.get("clientId")):
                        pass
            except Exception as error:
                self.state = f"没连上（{type(error).__name__}），{wait} 秒后再试"
            self._closing.wait(wait)
            wait = min(wait * 2, 8)

    def _step(self, ws, me):
        last = self._closing.is_set()  # 退出前把最后一条“没看见脸”发完
        if self._fresh.wait(0 if last else .5):
            self._fresh.clear()
            ws.send(json.dumps(self._latest, ensure_ascii=False))
            self.sent += 1
        while True:
            try:
                heard = json.loads(ws.recv(timeout=0))
            except TimeoutError:
                return not last
            if heard.get("type") == "vision.perception" and heard.get("from") not in (None, me):
                self.others = True


def fake_faces(fps):
    """一张假脸左右走、忽近忽远，每 20 秒走开 4 秒。"""
    began = time.monotonic()
    while True:
        t = time.monotonic() - began
        size = 230 + 90 * math.sin(t * .5)
        x, y = 640 + 430 * math.sin(t * .9), 320 + 90 * math.sin(t * .6)
        yield (None if t % 20 > 16 else (x - size / 2, y - size * .6, size, size * 1.2)), 1280, 720
        time.sleep(1 / fps)


class Finder:
    def __init__(self, cv2):
        import numpy as np

        self.cv2, self.size, self.last = cv2, None, None
        # 从内存加载：Windows 上 OpenCV 打不开带中文的路径。
        self.net = cv2.FaceDetectorYN.create(
            "onnx", np.frombuffer(MODEL.read_bytes(), np.uint8), np.empty(0, np.uint8), (FIND_WIDTH, 360), .7, .3, 50)

    def __call__(self, frame):
        height, width = frame.shape[:2]
        scale = width / FIND_WIDTH
        size = (FIND_WIDTH, round(height / scale))
        if size != self.size:
            self.net.setInputSize(size)
            self.size = size
        _, rows = self.net.detect(self.cv2.resize(frame, size, interpolation=self.cv2.INTER_AREA))
        face = pick([tuple(float(v) * scale for v in row[:4]) for row in rows] if rows is not None else [], self.last)
        self.last = face or self.last
        return face


def open_camera(cv2, camera):
    if not camera.isdigit():
        return cv2.VideoCapture(camera)
    backend = {"Windows": cv2.CAP_DSHOW, "Darwin": cv2.CAP_AVFOUNDATION}.get(platform.system(), cv2.CAP_ANY)
    capture = cv2.VideoCapture(int(camera), backend)
    # 不要 MJPG 的话，不少摄像头在 720p 下一秒只有 10 帧。
    for key, value in ((cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG")), (cv2.CAP_PROP_FRAME_WIDTH, 1280),
                       (cv2.CAP_PROP_FRAME_HEIGHT, 720), (cv2.CAP_PROP_FPS, 30), (cv2.CAP_PROP_BUFFERSIZE, 1)):
        capture.set(key, value)
    return capture


CAMERA_HELP = ("摄像头没有画面。先看是不是被会议软件占用，再试 --camera 1。\n"
               "Mac：系统设置 → 隐私与安全性 → 摄像头，勾上你用的终端，再重开终端。\n"
               "Windows：设置 → 隐私和安全性 → 相机，打开“允许桌面应用访问相机”。")


def camera_faces(args):
    import cv2

    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
    capture, find, shown = open_camera(cv2, args.camera), Finder(cv2), False
    film = not args.camera.isdigit()
    pace = 1 / (capture.get(cv2.CAP_PROP_FPS) or 30) if film else 0
    blank_since = sent_at = time.monotonic()
    try:
        while True:
            began = time.monotonic()
            ok, frame = capture.read()
            if not ok:
                if film and capture.get(cv2.CAP_PROP_POS_FRAMES) > 0:
                    capture.set(cv2.CAP_PROP_POS_FRAMES, 0)  # 视频放完从头再来
                    continue
                if began - blank_since > 8:  # Mac 第一次会弹窗要权限，等一等
                    raise SystemExit(CAMERA_HELP)
                time.sleep(.2)
                continue
            blank_since = began
            if not film and began - sent_at < 1 / args.fps - .008:  # 帧早到几毫秒不算超速
                continue
            sent_at = began
            if args.mirror:
                frame = cv2.flip(frame, 1)
            height, width = frame.shape[:2]
            face = find(frame)
            yield face, width, height
            if not args.no_window:
                view = cv2.flip(frame, 1)  # 给你看的画面像照镜子；发出去的坐标没有翻
                if face:
                    x, y, w, h = map(round, face)
                    cv2.rectangle(view, (width - x - w, y), (width - x, y + h), (90, 220, 120), 3)
                cv2.imshow("face demo - q to quit", cv2.resize(view, (640, round(640 * height / width))))
                if cv2.waitKey(1) & 0xFF in (27, ord("q")):
                    return
                visible = cv2.getWindowProperty("face demo - q to quit", cv2.WND_PROP_VISIBLE) >= 1
                if shown and not visible:  # 点了窗口的叉
                    return
                shown = shown or visible
            if pace:
                time.sleep(max(0, pace - (time.monotonic() - began)))
    finally:
        capture.release()
        if not args.no_window:
            cv2.destroyAllWindows()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--room", default="roomv3", help="roomv3 是 annie-b，roomv2 是 annie-a")
    parser.add_argument("--url", help="完整的频道地址；不写就按 config/rooms.toml 拼")
    parser.add_argument("--camera", default="0", help="第几个摄像头（从 0 数），或视频文件")
    parser.add_argument("--fps", type=float, default=30, help="每秒最多发几次；嵌入式慢的话调小看看效果")
    parser.add_argument("--name", default="未知", help="假装认出了这个人")
    parser.add_argument("--mirror", action="store_true", help="摄像头给的画面本来就是镜像时用（眼睛看反了就加上）")
    parser.add_argument("--fake", action="store_true", help="不用摄像头，发一张假脸")
    parser.add_argument("--no-window", action="store_true", help="不显示画面窗口")
    args = parser.parse_args()

    sender = Sender(args.url or room_url(args.room))
    print(f"发往 {sender.url}")
    sender.start()
    size, second, before, warned = (1280, 720), time.monotonic(), 0, False
    try:
        for count, (face, *size) in enumerate(fake_faces(args.fps) if args.fake else camera_faces(args)):
            body = message(face, *size, args.name)
            sender.put(body)
            if count == 0:
                print("第一条：" + json.dumps(body, ensure_ascii=False))
            now = time.monotonic()
            if now - second >= 1:
                where = "没看见脸" if face is None else (
                    f"脸在画面左起 {100 * (face[0] + face[2] / 2) / size[0]:.0f}%、上起 "
                    f"{100 * (face[1] + face[3] / 2) / size[1]:.0f}%，占宽 {100 * face[2] / size[0]:.0f}%")
                rate = (sender.sent - before) / (now - second)
                print(f"\r{sender.state} · 每秒发 {rate:.0f} 次 · {where}        ", end="", flush=True)
                second, before = now, sender.sent
            if sender.others and not warned:
                warned = True
                print("\n注意：这个频道里还有别的设备在发人脸坐标，两边会抢着指挥她的眼睛。先停掉一边，或用 --room 换一个。")
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # 连按两次 Ctrl+C 也把最后一条发完
        sender.put(message(None, *size, args.name))  # 告诉网页人走了，不用等它自己发现
        sender.close()
        print(f"\n已停止，共发 {sender.sent} 条")


if __name__ == "__main__":
    main()
