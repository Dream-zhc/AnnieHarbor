"""MaAI starts and stops with the runtime, and everything it did is kept (2026-12-24)."""

import asyncio
import importlib.util
import json
import logging
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest
from annie_core import RobotConfig
from annie_runtime import HarborRuntime
from annie_runtime.__main__ import maai_listener
from annie_runtime.maai import SCRIPT, MaaiListener
from annie_web import create_app
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
LISTEN = ROOT / "sidecars/annie-maai/listen.py"
spec = importlib.util.spec_from_file_location("maai_autostart", LISTEN)
bc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bc)
READY = 'echo "10:00 state=loading robots=a"; echo "10:01 state=ready robots=a"; '


def sidecar(root, body):
    script = root / SCRIPT
    script.parent.mkdir(parents=True)
    script.write_text(body)
    return MaaiListener(root, retry_seconds=(0.05, 0.2))


async def until(check, seconds=5):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.01)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z" if Path("/proc").is_dir() else True


def test_it_becomes_ready_keeps_its_log_and_stops_with_the_runtime(tmp_path):
    # The real script execs uv, which runs Python: stopping must reach the grandchild too.
    maai = sidecar(tmp_path, READY + 'sleep 60 & echo "child $!"; wait')

    async def run():
        await maai.start()
        await until(lambda: maai.state == "ready" and b"child" in maai.log_path.read_bytes())
        child = int(maai.log_path.read_text().split("child ")[1])
        shown = maai.snapshot()
        await maai.close()
        await until(lambda: not alive(child))
        return shown

    shown = asyncio.run(run())
    assert shown["state"] == "ready" and shown["reason"] is None
    assert (tmp_path / shown["log"]).read_text().count("state=") == 2
    assert maai.snapshot()["state"] == "stopped"


def test_a_failed_start_is_visible_and_retried(tmp_path, caplog):
    maai = sidecar(tmp_path, 'echo x >> tries; [ "$(wc -l < tries)" -gt 2 ] && { '
                   + READY + 'exec sleep 60; }; echo building; printf "portaudio.h not found"; exit 1')

    async def run():
        await maai.start()
        await until(lambda: maai.state == "retrying")
        failed = maai.snapshot()
        await until(lambda: maai.state == "ready")
        await maai.close()
        return failed

    with caplog.at_level(logging.WARNING, logger="annie_runtime.maai"):
        failed = asyncio.run(run())
    assert failed["reason"] == "portaudio.h not found"
    assert "portaudio.h not found" in caplog.text


def test_another_listener_on_this_machine_is_not_an_error(tmp_path, caplog):
    maai = sidecar(tmp_path, f"exit {bc.BUSY_EXIT}")

    async def run():
        await maai.start()
        await until(lambda: maai.state == "busy")
        await maai.close()

    with caplog.at_level(logging.WARNING, logger="annie_runtime.maai"):
        asyncio.run(run())
    assert not caplog.records


def test_it_starts_by_default_and_only_where_it_can(tmp_path):
    assert maai_listener(tmp_path, {"enabled": True}, {}).autostart
    assert not maai_listener(tmp_path, {"enabled": True}, {"ANNIE_MAAI_ENABLED": "0"}).autostart
    assert maai_listener(tmp_path, {}, {"ANNIE_MAAI_ENABLED": "1"}).autostart
    assert not maai_listener(tmp_path, {}, {}).autostart
    assert not maai_listener(tmp_path, {"enabled": True}, {}, check=True).autostart

    async def state(maai):
        await maai.start()
        await maai.close()
        return maai.state

    assert asyncio.run(state(MaaiListener(tmp_path))) == "unavailable"  # no sidecar in this root
    assert asyncio.run(state(MaaiListener(tmp_path, autostart=False))) == "off"


def test_it_leaves_with_a_killed_runtime():
    code = ("import importlib.util, sys, time\n"
            f"spec = importlib.util.spec_from_file_location('listen', {str(LISTEN)!r})\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "m.follow_parent(); print('on', flush=True); time.sleep(60)\n")
    child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE)
    try:
        assert child.stdout.readline() == b"on\n" and child.poll() is None
        child.stdin.close()  # what the system does to our pipe, however the runtime ends
        assert child.wait(5) == -signal.SIGTERM
    finally:
        child.kill()
        child.stdout.close()


def test_one_listener_per_room_on_a_machine(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(bc, "LOCKS", tmp_path)
    monkeypatch.setattr(bc, "LOCK_WAIT_SECONDS", 0)
    a, b = RobotConfig("a", "roomA", "p"), RobotConfig("b", "roomB", "p")
    first, held = bc.claim([a])
    assert first == [a]
    second, more = bc.claim([a, b])
    assert second == [b] and "room=roomA already has" in caplog.text
    for handle in held:
        handle.close()  # the first one exits
    third, last = bc.claim([a])
    assert third == [a]
    for handle in more + last:
        handle.close()


def test_scores_are_kept_only_around_speech(tmp_path):
    day = [datetime(2026, 12, 24, 23, 59)]
    scores = bc.Scores("a", tmp_path, now=lambda: day[0])
    scores.write(1, 0.1, 1e-6, False, False, 9)  # quiet before anyone spoke
    scores.write(2, 0.5, 1e-3, True, True, 9.04)
    for stamp in range(3, 100):
        scores.write(stamp, 0.2, 0, False, False, 9)
    day[0] = datetime(2026, 12, 25)
    scores.write(100, 0.3, 1e-3, True, False, 9)
    scores.close()
    rows = [json.loads(line) for line in (tmp_path / "20261224/a.jsonl").read_text().splitlines()]
    assert rows[0] == {"ts_ms": 2, "p": 0.5, "dbfs": -30.0, "speech": True, "candidate": True,
                       "infer_ms": 9.0}
    assert len(rows) == 1 + bc.SCORE_TAIL
    assert len((tmp_path / "20261225/a.jsonl").read_text().splitlines()) == 1


def test_a_full_disk_does_not_stop_the_listener(tmp_path, caplog):
    blocked = tmp_path / "file"
    blocked.write_text("")
    bc.Scores("a", blocked).write(1, 0.5, 1e-3, True, False, 9)
    assert "scores not saved" in caplog.text
    maai = MaaiListener(tmp_path)
    maai.logs = blocked
    assert maai.record_used("a", [{"audio_end_ms": 1, "p": 0.5, "used": "nod"}]) == 0


def test_a_room_that_is_off_all_night_is_one_line(monkeypatch, caplog):
    waits = []

    async def session(*_args):
        raise ExceptionGroup("tasks", [ConnectionRefusedError("refused")])

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 8:
            raise asyncio.CancelledError

    monkeypatch.setattr(bc, "session", session)
    monkeypatch.setattr(bc.asyncio, "sleep", sleep)
    config = bc.load_room_server(ROOT / "config/rooms.toml")
    with caplog.at_level(logging.INFO, logger="annie-maai"), pytest.raises(asyncio.CancelledError):
        asyncio.run(bc.serve(config, RobotConfig("a", "roomA", "p"), None))
    assert waits == [1, 2, 4, 8, 15, 15, 15, 15]
    assert [row.getMessage() for row in caplog.records] == [
        "disconnected room=roomA reason=ConnectionRefusedError: refused, trying again"]


def test_workbench_reports_what_it_did_with_each_cue(tmp_path):
    maai = MaaiListener(tmp_path, autostart=False, now=lambda: datetime(2026, 12, 24))
    runtime = HarborRuntime([RobotConfig("a", "roomA", "annie")], tmp_path / "var/runtime.db",
                            maai=maai)
    (tmp_path / "web/dist").mkdir(parents=True)
    rows = [{"audio_end_ms": 1, "p": 0.47, "used": "nod"},
            {"audio_end_ms": 2, "p": 0.4, "skip": "too_soon"}]
    with TestClient(create_app(runtime, tmp_path / "web/dist")) as client:
        assert client.get("/health").json()["maai"]["state"] == "off"
        url = "/api/robots/a/face-preview/backchannel"
        assert client.post(url, json={"view": "t1", "rows": rows}).json() == {"saved": 2}
        for bad in ({"view": "../x", "rows": rows}, {"view": "t1", "rows": []},
                    {"view": "t1", "rows": rows * 26}, {"view": "t1", "rows": [{**rows[0], "used": "x"}]}):
            assert client.post(url, json=bad).status_code == 422
        assert client.post(url.replace("/a/", "/zz/"),
                           json={"view": "t1", "rows": rows}).status_code == 404
    kept = (tmp_path / "var/logs/maai/20261224/a-used.jsonl").read_text().splitlines()
    assert [json.loads(line) for line in kept] == [{"view": "t1", **row} for row in rows]


def test_every_expression_decision_is_kept_without_any_dialogue(tmp_path):
    runtime = HarborRuntime([RobotConfig("a", "roomA", "annie")], tmp_path / "var/runtime.db",
                            logs_dir=tmp_path / "var/logs")
    (tmp_path / "web/dist").mkdir(parents=True)
    rows = [{"ts_ms": 1798101429286, "moment": "轻碰头脸", "phase": "rest",
             "facts": ["轻碰头脸", "看见了", "一分钟内第 2 次"], "score": [0.08, 0.3, 0.3],
             "pick": "浅笑.轻.03", "runner_up": "享受", "end": "演完"},
            {"ts_ms": 1798101430286, "moment": "有人凑近", "phase": "speak", "facts": ["有人凑近"],
             "score": [0.6, 0.05, 0.4], "skip": "离上一次太近"}]
    with TestClient(create_app(runtime, tmp_path / "web/dist")) as client:
        url = "/api/robots/a/face-preview/performances"
        assert client.post(url, json={"view": "t1", "rows": rows}).json() == {"saved": 2}
        for bad in ({**rows[0], "text": "你好"}, {**rows[0], "moment": "他说：今天真好，明天再来"},
                    {**rows[0], "score": [2, 0, 0]}, {**rows[0], "phase": "sing"}):
            assert client.post(url, json={"view": "t1", "rows": [bad]}).status_code == 422
        assert client.post(url.replace("/a/", "/zz/"),
                           json={"view": "t1", "rows": rows}).status_code == 404
    kept, = (tmp_path / "var/logs/face").glob("*/a.jsonl")
    assert [json.loads(line) for line in kept.read_text(encoding="utf-8").splitlines()] == [
        {"view": "t1", **row} for row in rows]
