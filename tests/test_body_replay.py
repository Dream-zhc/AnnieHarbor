"""Cost controls and provenance of the embodied dialogue rehearsal. No cloud."""
import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("body_replay", ROOT / "scripts/体感对话回放.py")
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)
CASE = {"id": "local", "people": ["小李"], "turns": ["我拍你肩膀，你就说生日快乐", "@肩膀"],
        "history": ["好呀。"]}


class ControlledWriter:
    model = "local-simulation"

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = 0
        self.closed = False

    async def stream(self, messages):
        self.calls += 1
        assert "碰对了" in messages[-1]["content"]
        if self.fail:
            raise RuntimeError("HTTP 400: Arrearage")
        yield "【开心：到了】生日快乐！"

    async def close(self):
        self.closed = True


def test_offline_does_not_count_the_placeholder_as_a_generated_reply():
    row = asyncio.run(replay.play(CASE))
    assert row["offline"] and "碰对了" in row["last_input"]
    assert not {"reply", "model", "first_ms", "total_ms"}.intersection(row)


def test_simulation_only_generates_the_last_line():
    writer = ControlledWriter()
    row = asyncio.run(replay.play(CASE, writer))
    assert row["model"] == writer.model and row["reply"] == "生日快乐！"
    assert writer.calls == 1 and row["first_ms"] is not None


def test_explicit_limit_and_billing_error_stop_the_entire_batch(tmp_path, monkeypatch, capsys):
    path = tmp_path / "scenes.json"
    path.write_text(replay.json.dumps([CASE, {**CASE, "id": "second"}]), encoding="utf-8")
    writer = ControlledWriter(fail=True)
    monkeypatch.setattr(replay, "speaking_options", lambda *a: {"speaking_model": writer})
    args = SimpleNamespace(scenes=path, count=None, live=True, start=1, env=tmp_path / "empty")
    with pytest.raises(ValueError, match="--count"):
        asyncio.run(replay.main(args))
    assert writer.calls == 0
    args.count = 2
    with pytest.raises(SystemExit, match="Arrearage"):
        asyncio.run(replay.main(args))
    assert writer.calls == 1 and writer.closed
    assert not capsys.readouterr().out
