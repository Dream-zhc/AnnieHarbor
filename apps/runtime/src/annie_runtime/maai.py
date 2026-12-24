"""Starts the MaAI listening sidecar with the runtime and keeps what it did (2026-12-24).

sidecars/annie-maai hears each Room's microphone and publishes when a listener would react
(face_backchannel on reb_sam); the workbench turns that into a nod or a raised brow. It has
its own Torch environment, so it stays a child process and is never imported here.

A failed start never touches the conversation: it is logged, shown in /health and on the
workbench, and tried again. Kept under var/logs:

- maai-<start time>.log       everything the sidecar printed (installing, loading, errors)
- maai/<day>/<robot>.jsonl       every score while someone spoke, written by the sidecar
- maai/<day>/<robot>-used.jsonl  what the workbench did with each cue, and why not
"""

import asyncio
import json
import logging
import os
import re
import signal
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)
SCRIPT = "sidecars/annie-maai/start.sh"
BUSY_EXIT = 3  # listen.py: every Room already has a listener on this machine
RETRY_SECONDS = (5, 30, 120, 300)
STABLE_SECONDS = 60  # it ran this long: the next failure starts from the short wait again
STOP_SECONDS = 3
_STATE = re.compile(rb"\bstate=(loading|ready)\b")


class MaaiListener:
    def __init__(self, root, *, autostart=True, retry_seconds=RETRY_SECONDS, now=datetime.now):
        self.root = Path(root)
        self.autostart = autostart
        self.retry_seconds = retry_seconds
        self.now = now
        self.logs = self.root / "var/logs"
        self.log_path = None
        self.reason = None
        self.process = None
        self.task = None
        self._rest = self._last_line = b""
        self._set("off")

    def _set(self, state, reason=None):
        self.state, self.reason, self.since = state, reason, time.monotonic()

    def snapshot(self):
        """off | starting | loading | ready | busy | retrying | unavailable | stopped.

        "ready" means the model is loaded and listening, not that a microphone is streaming.
        """
        return {"state": self.state, "reason": self.reason,
                "for_s": round(time.monotonic() - self.since),
                "log": str(self.log_path.relative_to(self.root)) if self.log_path else None}

    async def start(self):
        if not self.autostart or self.task is not None:
            return
        script = self.root / SCRIPT
        if os.name != "posix" or not script.is_file():
            self._set("unavailable", "only started by itself on macOS and Linux"
                      if os.name != "posix" else f"{SCRIPT} not found")
            log.warning("MaAI 倾听未自动启动：%s", self.reason)
            return
        self.logs.mkdir(parents=True, exist_ok=True)
        self.log_path = self.logs / f"maai-{self.now():%Y%m%d-%H%M%S}.log"
        self.task = asyncio.create_task(self._run(script), name="maai-listener")

    async def close(self):
        if self.task is None:
            return
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.task = None
        self._set("stopped")

    async def _run(self, script):
        failures = 0
        while True:
            started = time.monotonic()
            self._set("starting")
            log.info("MaAI 倾听正在启动，日志 %s", self.log_path)
            try:
                code = await self._listen(script)
                said = self._rest.strip() or self._last_line
                reason = said.decode("utf-8", "replace").strip()[:200] or f"exit code {code}"
            except OSError as exc:
                code, reason = None, f"{type(exc).__name__}: {exc}"
            if time.monotonic() - started >= STABLE_SECONDS:
                failures = 0
            wait = self.retry_seconds[min(failures, len(self.retry_seconds) - 1)]
            failures += 1
            if code == BUSY_EXIT:
                wait = max(self.retry_seconds)
                self._set("busy", "another MaAI listener already covers these Rooms")
                log.info("这些房间已有 MaAI 在监听，%s 秒后再看", wait)
            else:
                self._set("retrying", reason)
                log.warning("MaAI 倾听已退出 code=%s，%s 秒后重试：%s", code, wait, reason)
            await asyncio.sleep(wait)

    async def _listen(self, script):
        """Run it once and keep every line; returns its exit code."""
        self._rest = self._last_line = b""
        # Its own process group: Ctrl+C reaches only us, and stopping it takes uv and Python along.
        # Our end of its stdin closes when we exit, even killed, and it follows (--with-parent).
        self.process = process = await asyncio.create_subprocess_exec(
            "sh", str(script), "--with-parent", cwd=self.root, start_new_session=True,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
        try:
            while chunk := await process.stdout.read(8192):
                await asyncio.to_thread(self._append, chunk)
                self._read_state(chunk)
            return await process.wait()
        finally:
            await self._stop(process)

    def _append(self, chunk):
        try:
            with self.log_path.open("ab") as file:
                file.write(chunk)
        except OSError as exc:
            log.warning("MaAI 日志写入失败：%s", exc)

    def _read_state(self, chunk):
        *lines, rest = (self._rest + chunk).split(b"\n")
        self._rest = rest[-2000:]
        for line in lines:
            if line.strip():
                self._last_line = line  # what it said last is usually why it stopped
            if (found := _STATE.search(line)) and self.state != found[1].decode():
                self._set(found[1].decode())
                if self.state == "ready":
                    log.info("MaAI 倾听已就绪")

    async def _stop(self, process):
        for how in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, how)
            except ProcessLookupError:
                break
            except PermissionError:  # macOS: the group holds only already-dead processes
                break
            try:
                await asyncio.wait_for(process.wait(), STOP_SECONDS)
            except asyncio.TimeoutError:
                continue
            if how is signal.SIGTERM:
                break
        self.process = None

    def record_used(self, robot_id, rows):
        """What the workbench did with each cue; blocking file write, call it in a thread."""
        folder = self.logs / "maai" / f"{self.now():%Y%m%d}"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / f"{robot_id}-used.jsonl").open("a", encoding="utf-8") as file:
                file.writelines(json.dumps(row, separators=(",", ":")) + "\n" for row in rows)
        except OSError as exc:
            log.warning("MaAI 采用记录写入失败 robot=%s error=%s", robot_id, exc)
            return 0
        return len(rows)
