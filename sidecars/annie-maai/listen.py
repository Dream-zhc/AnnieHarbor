"""Optional MaAI Chinese BC for 3D listening gestures. Never controls speech or hardware.

The runtime starts it by itself (annie_runtime.maai, config [maai]); start.sh still runs it by hand.
Every score while someone speaks is kept in var/logs/maai/<day>/<robot>.jsonl for tuning.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import math
import os
import signal
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

from annie_adapters import (
    VERIFIED_MIC_FORMAT,
    RoomPcmConnection,
    decode_room_binary_frame,
    load_robots,
    load_room_server,
    parse_room_welcome,
)
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "var/models/maai-bc"
SCORES = ROOT / "var/logs/maai"
LOCKS = ROOT / "var/tmp"
BLOCK = VERIFIED_MIC_FORMAT.bytes_per_frame * 5  # 100 ms, mono 16 kHz s16le
BUSY_EXIT = 3  # every Room asked for already has a listener; annie_runtime.maai reads this
LOCK_WAIT_SECONDS = 5  # a runtime being replaced takes a moment to stop its own listener
SCORE_TAIL = 30  # blocks still written after the voice stops (p_bc often peaks there)
SUMMARY_SECONDS = 60
log = logging.getLogger("annie-maai")


def claim(robots):
    """One listener per Room on this machine: a second one would only double the work.

    Returns the robots whose Room is free, and the open lock files to keep until exit.
    """
    try:
        import fcntl
    except ImportError:  # Windows: started by hand only
        return list(robots), []
    LOCKS.mkdir(parents=True, exist_ok=True)
    free, held, waiting = [], [], list(robots)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while waiting:
        for robot in list(waiting):
            handle = (LOCKS / f"maai-{robot.room_id}.lock").open("a")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                handle.close()
                continue
            waiting.remove(robot)
            free.append(robot)
            held.append(handle)
        if not waiting or time.monotonic() >= deadline:
            break
        time.sleep(0.2)
    for robot in waiting:
        log.warning("room=%s already has a MaAI listener on this machine, skipped", robot.room_id)
    return free, held


def follow_parent():
    """Started by the runtime: our stdin is its pipe and closes however it exits, even killed."""
    def wait():
        while os.read(0, 1024):
            pass
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=wait, daemon=True).start()


class Scores:
    """Each score while someone speaks and shortly after, one JSON line per 100 ms.

    Numbers only, no audio or text: about 3.5 MB per hour of speech, nothing while it is quiet.
    """

    def __init__(self, robot_id, root=None, now=datetime.now):
        self.robot_id, self.root, self.now = robot_id, Path(root or SCORES), now
        self.day = self.file = None
        self.tail = 0

    def write(self, stamp, probability, power, activity, cue, infer_ms):
        if activity:
            self.tail = SCORE_TAIL
        elif self.tail:
            self.tail -= 1
        else:
            return
        day = f"{self.now():%Y%m%d}"
        try:
            if day != self.day:
                self.close()
                (self.root / day).mkdir(parents=True, exist_ok=True)
                self.file = (self.root / day / f"{self.robot_id}.jsonl").open("a", buffering=1)
                self.day = day
            self.file.write(json.dumps({
                "ts_ms": stamp, "p": round(probability, 4),
                "dbfs": round(10 * math.log10(max(power, 1e-12)), 1),
                "speech": activity, "candidate": cue, "infer_ms": round(infer_ms, 1),
            }, separators=(",", ":")) + "\n")
        except OSError as exc:  # a full disk must not stop her from listening
            log.warning("scores not saved robot=%s error=%s", self.robot_id, exc)
            self.day = self.file = None

    def close(self):
        if self.file is not None:
            self.file.close()
        self.day = self.file = None


def weight(name, url, digest):
    """Check both cached and downloaded files before handing them to Torch."""
    target = MODELS / name
    MODELS.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=ROOT / "var/tmp") as temp:
            path = Path(temp) / name
            subprocess.run(["curl", "-fsSL", "--retry", "2", "--max-time", "180",
                            "--proto", "=https", url, "-o", str(path)], check=True)
            verify(path, digest)
            path.replace(target)
    else:
        verify(target, digest)
    return str(target)


def verify(path, digest):
    with path.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
            raise ValueError(f"模型校验失败 {path}")


class Predictor:
    def __init__(self):
        import numpy as np
        import torch
        from maai import Maai, MaaiInput

        torch.set_num_threads(1)
        bc = weight("bc.pt", "https://huggingface.co/maai-kyoto/vap_bc_ch/resolve/"
                    "003e16c3ac9ced903d3b1d082f54f882ee015616/vap-bc_state_dict_ch_10hz_20000msec.pt",
                    "6cd5d11131a4dc9469e38ac133215b29b9b8784ed2ea24c0807e7845981ec9a6")
        cpc = weight("cpc.pt", "https://dl.fbaipublicfiles.com/librilight/CPC_checkpoints/60k_epoch4-d0f474de.pt",
                     "d0f474de968c7243c20f43dee1626681618f2f150d3e638e82b79e22563b17f1")
        self.model = Maai(mode="bc", lang="ch", frame_rate=10, context_len_sec=20,
                          audio_ch1=MaaiInput.Chunk(), audio_ch2=MaaiInput.Chunk(),
                          device="cpu", local_model=bc, cpc_model=cpc)
        # Upstream's listening-only setup: user on ch1, silent listener on ch2.
        self.silent = np.zeros(BLOCK // 2, dtype=np.float32)
        self.lock = threading.Lock()
        self.score(bytes(BLOCK), True)

    def score(self, pcm, reset):
        import numpy as np

        # A cancelled to_thread may still be finishing when a new connection starts.
        with self.lock:
            if reset:
                self.model.reset_runtime_state()
            x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            self.model.process(x, self.silent)
            probability = float(self.model.result_dict_queue.get_nowait()["p_bc"])
        return probability, float(np.mean(x * x))


class Candidates:
    """One cue per rising edge. p_bc may peak long after the speaker has stopped."""

    def __init__(self):
        self.armed = True
        self.previous = 0
        self.quiet = 3
        self.loud = 0
        self.activity = False

    def update(self, probability, power):
        self.quiet = 0 if power >= 1e-5 else self.quiet + 1  # -50 dBFS
        # A brief visual orienting cue only. Energy has no authority over ASR or wake state.
        self.loud = self.loud + 1 if power >= 3.16e-5 else 0
        if self.loud >= 2:
            self.activity = True
        elif self.quiet >= 3:
            self.activity = False
        if probability < 0.20:
            self.armed = True
        rise = self.armed and probability >= 0.36 and (self.previous >= 0.25 or probability >= 0.48)
        self.previous = probability
        if rise:
            self.armed = False
        return rise and self.quiet <= 2


class Input:
    """One room per instance. Never queue seconds of speech behind slow inference."""

    def __init__(self):
        self.blocks = asyncio.Queue(maxsize=2)
        self.epoch = 0
        self.last = -math.inf
        self.rest = bytearray()

    def reset(self):
        self.epoch += 1
        self.rest.clear()
        while not self.blocks.empty():
            self.blocks.get_nowait()

    def receive(self, frame):
        decoded = decode_room_binary_frame(frame)
        if not decoded or decoded[0] != "MIC_AUDIO":
            return
        pcm = decoded[1]
        now = time.monotonic()
        if not pcm or len(pcm) % 2 or len(pcm) > 2 * BLOCK:
            self.reset()
            return
        if now - self.last > 0.30:
            self.reset()
        self.last = now
        self.rest.extend(pcm)
        while len(self.rest) >= BLOCK:
            if self.blocks.full():
                self.epoch += 1
                while not self.blocks.empty():
                    self.blocks.get_nowait()
            self.blocks.put_nowait((self.epoch, now, time.time_ns() // 1_000_000, bytes(self.rest[:BLOCK])))
            del self.rest[:BLOCK]


async def publish(robot, source, predictor, socket, scores=None):
    epoch = None
    sent = -math.inf
    summary_at = time.monotonic() + SUMMARY_SECONDS
    counts = dict.fromkeys(("blocks", "speech", "candidates", "late"), 0)
    while True:
        generation, at, stamp, pcm = await source.blocks.get()
        reset = epoch != generation
        if reset:
            candidates = Candidates()
            epoch = generation
        start = time.monotonic()
        if start >= summary_at:
            log.info("last minute room=%s %s", robot.room_id,
                     " ".join(f"{name}={value}" for name, value in counts.items()))
            counts = dict.fromkeys(counts, 0)
            summary_at = start + SUMMARY_SECONDS
        if start - at > 0.2:
            counts["late"] += 1
            epoch = None
            continue
        probability, power = await asyncio.to_thread(predictor.score, pcm, reset)
        end = time.monotonic()
        if generation != source.epoch or end - at > 0.25 or not 0 <= probability <= 1:
            counts["late"] += 1
            epoch = None
            continue
        previous = candidates.activity
        cue = candidates.update(probability, power)
        counts["blocks"] += 1
        counts["speech"] += candidates.activity
        counts["candidates"] += cue
        if scores is not None:
            scores.write(stamp, probability, power, candidates.activity, cue, (end - start) * 1000)
        if not cue and not reset and previous == candidates.activity and end - sent < 0.45:
            continue
        event = {"type": "face_backchannel", "robot_id": robot.robot_id, "room_id": robot.room_id,
                 "audio_end_ms": stamp, "p_bc": round(probability, 4), "candidate": cue,
                 "activity": candidates.activity, "infer_ms": round((end - start) * 1000, 1)}
        await asyncio.wait_for(socket.send(json.dumps(event, separators=(",", ":"))), 0.2)
        sent = end
        if cue:
            log.info("candidate room=%s p=%.2f infer_ms=%s", robot.room_id, probability, event["infer_ms"])


async def session(config, robot, predictor, scores):
    # SAM can echo other publishers (including face frames). Drain without interpreting them.
    async with connect(config.url_for(robot.room_id, "sam"), proxy=None,
                       open_timeout=5, close_timeout=1) as socket:
        welcome = parse_room_welcome(json.loads(await asyncio.wait_for(socket.recv(), 5)))
        if welcome.room != robot.room_id or welcome.robot_id != config.channels["sam"]:
            raise ValueError("Room/channel mismatch")
        source = Input()
        mic = RoomPcmConnection(config, robot.room_id, source.receive, source.reset)
        mic.start()
        try:
            async with asyncio.TaskGroup() as tasks:
                worker = tasks.create_task(publish(robot, source, predictor, socket, scores))
                async for _ in socket:
                    pass
                worker.cancel()
        finally:
            await mic.stop()


async def serve(config, robot, predictor, scores=None):
    wait, told = config.reconnect_min_sec, None
    while True:
        started, unexpected = time.monotonic(), None
        try:
            await session(config, robot, predictor, scores)
            reason = "Room closed the connection"
        except Exception as exc:
            while isinstance(exc, BaseExceptionGroup):
                exc = exc.exceptions[0]
            reason = f"{type(exc).__name__}: {exc}"
            if not isinstance(exc, (OSError, WebSocketException)):
                unexpected = exc
        if time.monotonic() - started > 30:
            wait, told = config.reconnect_min_sec, None
        if reason != told:  # a Room that is off all night is one line, not one a second
            log.warning("disconnected room=%s reason=%s, trying again", robot.room_id, reason,
                        exc_info=unexpected)
            told = reason
        await asyncio.sleep(wait)
        wait = min(wait * 2, config.reconnect_max_sec)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-dir", type=Path, default=ROOT / "config")
    parser.add_argument("--robot", help="只运行这一台机器人，默认运行配置中启用监听的机器人")
    parser.add_argument("--with-parent", action="store_true",
                        help="由主程序拉起时使用：标准输入关闭（主程序退出）就一起退出")
    args = parser.parse_args()
    if args.with_parent:
        follow_parent()
    config = load_room_server(args.config_dir / "rooms.toml")
    robots = [r for r in load_robots(args.config_dir / "robots.toml")
              if r.enabled and r.listen_enabled and (not args.robot or r.robot_id == args.robot)]
    if not robots or len({r.room_id for r in robots}) != len(robots):
        parser.error("需要已启用监听且房间独立的机器人")
    robots, _locks = claim(robots)
    if not robots:
        raise SystemExit(BUSY_EXIT)
    log.info("state=loading robots=%s", ",".join(r.robot_id for r in robots))
    workers = [(r, Predictor()) for r in robots]
    log.info("state=ready robots=%s", ",".join(r.robot_id for r in robots))
    await asyncio.gather(*(serve(config, r, model, Scores(r.robot_id)) for r, model in workers))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
