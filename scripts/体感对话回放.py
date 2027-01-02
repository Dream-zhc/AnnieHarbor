"""小安妮体感回归。默认离线，真实生成须显式指定 --live 和本次请求上限 --count。

每个场景重放固定的公开前文，只有最后一次刺激允许访问说话模型。实时听写由脚本模拟。
不调用云端出题、评分、记忆整理或 TTS。遇到模型出错、静默或替补立即停，绝不拿假回答评分。
"""
import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
import tomllib
from pathlib import Path

from annie_runtime.__main__ import load_local_env, speaking_options

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import 说话模型对照 as sim  # noqa: E402
from 传感现场回放 import GAS, HEAD, NEAR, press  # noqa: E402

PACKETS = {"@头顶": HEAD, "@额头": press(1), "@鼻子": press(2), "@脸颊": press(3),
           "@肩膀": press(4), "@重按": press(1, 5), "@气味": GAS, "@靠近": NEAR}


class Replay(sim.Script):
    """Fixed prefix. A failed stream may trigger the runtime's scripted fallback, never a result."""

    def __init__(self, prefix, writer):
        super().__init__()
        self.prefix, self.writer = prefix, writer
        self.error = None
        self.index = 0
        if writer:
            self.model = writer.model

    async def stream(self, messages):
        index = len(self.asked)
        self.asked.append(messages)
        if index != self.index or index > len(self.prefix):
            self.error = RuntimeError("场景与模型调用次数不一致")
            raise self.error
        if index < len(self.prefix) or not self.writer:
            text = self.prefix[index] if index < len(self.prefix) else "回放结束。"
            yield "【平静：接着聊】" + text
            return
        try:
            async for chunk in self.writer.stream(messages):
                yield chunk
        except Exception as exc:
            self.error = exc
            raise


async def play(case, writer=None):
    robot = sim.load_robots(ROOT / "config/robots.toml")[0]
    rid = robot.robot_id
    source = f"room:{robot.room_id}:main-event"
    defaults = tomllib.loads((ROOT / "config/runtime_defaults.toml").read_text(encoding="utf-8"))
    script = Replay(case["history"], writer)
    if len(case["turns"]) != len(script.prefix) + 1:
        raise ValueError("每次前文输入都需要配一条固定回答")
    folder = ROOT / "var/tmp"
    folder.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix="body-replay-") as tmp:
        runtime = sim.HarborRuntime(
            [robot], Path(tmp) / "replay.db", realtime_key="offline", realtime_socket_factory=sim.Provider,
            persona_profiles=sim.load_personas(ROOT / "config/personas.toml"), inner_life_enabled=True,
            event_habituation=defaults["events"]["habituation"], memory_chat=sim.NoConsolidation(),
            speaking_model=script)
        runtime.bind_input_source(source, [rid])
        client, monitor = runtime.realtime[rid], runtime.room_monitors[rid]
        client.visual_observer = lambda: monitor.current_visual(connected=True)

        def events(kind):
            return [e for e in client.events if e["kind"] == kind]

        await runtime.start()
        try:
            await sim.until(lambda: client.ready)
            for index, line in enumerate(case["turns"]):
                script.index = index
                for _ in range(5):
                    monitor.on_visual(sim.view(case["people"], case["people"], action=case.get("action"),
                                               holding=case.get("holding")))
                before = len(events("turn.done"))
                start = time.monotonic()
                if line.startswith("@"):
                    packet = PACKETS[line]
                    runtime.dispatch_room_event(source, packet)
                    event = runtime.external_events(rid)["events"][-1]
                    if event["decision"] != "need_response":
                        raise RuntimeError(f"没有触发回复，原因 {event['reason']}")
                    if packet.get("id") in (1, 2, 3, 4):
                        runtime.dispatch_room_event(source, press(packet["id"], 0))
                else:
                    put, item = client.socket.socket.inbound.put_nowait, f"u{index}"
                    put({"type": "input_audio_buffer.speech_started", "item_id": item})
                    put({"type": "input_audio_buffer.speech_stopped", "item_id": item})
                    client.socket.socket.answer()
                    put({"type": "conversation.item.input_audio_transcription.completed",
                         "item_id": item, "transcript": line})
                await sim.until(lambda n=before: script.error or len(events("turn.done")) > n, seconds=14)
                if script.error:
                    raise script.error
                end = events("turn.done")[-1]
                if index < len(script.prefix):
                    if end["text"] != script.prefix[index]:
                        raise RuntimeError("固定前文未能原样回放")
                    await asyncio.sleep(.04)
            author = next((e["model"] for e in reversed(events("reply.author"))
                           if e.get("turn_id") == end["turn_id"]), None)
            if (len(script.asked) != len(case["turns"]) or author != script.model
                    or end["status"] != "completed" or not end["text"].strip()):
                raise RuntimeError("缺少目标模型的完整回复，未计入结果")
            result = {"id": case["id"], "input": line, "chars": sum(len(m["content"]) for m in script.asked[-1])}
            if writer is None:
                return {**result, "offline": True, "last_input": script.asked[-1][-1]["content"]}
            return {**result, "model": author, "reply": end["text"], "first_ms": end["first_text_ms"],
                    "total_ms": round((time.monotonic() - start) * 1000)}
        finally:
            await runtime.close()


async def main(args):
    cases = json.loads(args.scenes.read_text(encoding="utf-8"))
    if args.start < 1 or args.start > len(cases) or (args.count is not None and args.count < 1):
        raise ValueError("起始编号或数量超出范围")
    cases = cases[args.start - 1:][:args.count]
    writer = None
    if args.live:
        if not args.count:
            raise ValueError("联网时必须用 --count 指定本次最多请求几次")
        load_local_env(args.env)
        llm = tomllib.loads((ROOT / "config/providers.toml").read_text(encoding="utf-8"))["llm"]
        options = speaking_options({"enabled": True}, llm, {**os.environ, "ANNIE_SPEAKING_SMART_MODEL": "off"})
        writer = options.get("speaking_model")
        if not writer:
            raise RuntimeError("没有可用的说话模型或密钥")
    try:
        for case in cases:
            try:
                result = await play(case, writer)
            except Exception as exc:
                code = str(exc) if isinstance(exc, RuntimeError) and str(exc).startswith("HTTP ") else type(exc).__name__
                raise SystemExit(f"{case['id']} 停止回放，{code}，未执行后续请求") from None
            print(json.dumps(result, ensure_ascii=False), flush=True)
    finally:
        if writer:
            await writer.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("scenes", type=Path)
    cli.add_argument("--live", action="store_true")
    cli.add_argument("--env", type=Path, default=ROOT / ".env")
    cli.add_argument("--count", type=int)
    cli.add_argument("--start", type=int, default=1, help="从第几题开始，从 1 计")
    asyncio.run(main(cli.parse_args()))
