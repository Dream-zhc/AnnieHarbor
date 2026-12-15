"""Optional MaAI Chinese BC for 3D listening gestures. Never controls speech or hardware."""

import argparse
import asyncio
import hashlib
import json
import logging
import math
import subprocess
import tempfile
import threading
import time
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

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "var/models/maai-bc"
BLOCK = VERIFIED_MIC_FORMAT.bytes_per_frame * 5  # 100 ms, mono 16 kHz s16le
log = logging.getLogger("annie-maai")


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


async def publish(robot, source, predictor, socket):
    epoch = None
    sent = -math.inf
    while True:
        generation, at, stamp, pcm = await source.blocks.get()
        reset = epoch != generation
        if reset:
            candidates = Candidates()
            epoch = generation
        start = time.monotonic()
        if start - at > 0.2:
            epoch = None
            continue
        probability, power = await asyncio.to_thread(predictor.score, pcm, reset)
        end = time.monotonic()
        if generation != source.epoch or end - at > 0.25 or not 0 <= probability <= 1:
            epoch = None
            continue
        previous = candidates.activity
        cue = candidates.update(probability, power)
        if not cue and not reset and previous == candidates.activity and end - sent < 0.45:
            continue
        event = {"type": "face_backchannel", "robot_id": robot.robot_id, "room_id": robot.room_id,
                 "audio_end_ms": stamp, "p_bc": round(probability, 4), "candidate": cue,
                 "activity": candidates.activity, "infer_ms": round((end - start) * 1000, 1)}
        await asyncio.wait_for(socket.send(json.dumps(event, separators=(",", ":"))), 0.2)
        sent = end
        if cue:
            log.info("candidate room=%s p=%.2f infer_ms=%s", robot.room_id, probability, event["infer_ms"])


async def session(config, robot, predictor):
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
                worker = tasks.create_task(publish(robot, source, predictor, socket))
                async for _ in socket:
                    pass
                worker.cancel()
        finally:
            await mic.stop()


async def serve(config, robot, predictor):
    while True:
        try:
            await session(config, robot, predictor)
        except Exception:
            log.exception("MaAI disconnected room=%s", robot.room_id)
        await asyncio.sleep(config.reconnect_min_sec)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-dir", type=Path, default=ROOT / "config")
    parser.add_argument("--robot", help="只运行这一台机器人，默认运行配置中启用监听的机器人")
    args = parser.parse_args()
    config = load_room_server(args.config_dir / "rooms.toml")
    robots = [r for r in load_robots(args.config_dir / "robots.toml")
              if r.enabled and r.listen_enabled and (not args.robot or r.robot_id == args.robot)]
    if not robots or len({r.room_id for r in robots}) != len(robots):
        parser.error("需要已启用监听且房间独立的机器人")
    workers = [(r, Predictor()) for r in robots]
    await asyncio.gather(*(serve(config, r, model) for r, model in workers))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
