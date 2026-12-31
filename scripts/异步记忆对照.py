"""只用虚构数据。默认对比本地召回，--live 再让同一文字模型分别使用两份检索结果。"""

import argparse
import asyncio
import json
import os
import runpy
import tempfile
import time
import tomllib
from pathlib import Path

import httpx
from annie_adapters.dialogue_bench import stream_text
from annie_adapters.net import cloud_proxy
from annie_brain.memory_index import MemoryIndex, faded, recall
from annie_brain.mind_memory import render, select
from annie_brain.mind_reply import messages
from annie_runtime.__main__ import dialogue_profiles, load_local_env, mind_factory

ROOT = Path(__file__).resolve().parents[1]
DAY = 86400000


def samples(now):
    for name in ("mind_recall_cases", "mind_holdout_cases", "mind_validation_cases"):
        group = runpy.run_path(str(ROOT / "tests" / f"{name}.py"))
        rows = [dict(id=k, text=v, kind="semantic", status="active", origin="auto",
                     version=1, source_created_ms=now) for k, v in group["FACTS"].items()]
        yield name, rows, group["QUERIES"]
    old = runpy.run_path(str(ROOT / "scripts" / "记忆上下文评测.py"))
    rows = [dict(id=k, text=v, kind=t, status="active", origin="auto", version=1,
                 source_created_ms=now-d*DAY, importance=w) for k, t, v, d, w in old["SEEDED"]]
    questions = [("相关", q, a) for q, a in old["RELATED"]]
    questions += [("需要关联", q, a) for q, a in old["INFERRED"]]
    questions += [("无关不打扰", q, ()) for q in old["UNRELATED"]]
    yield "既有题库", rows, questions


def compare(rows, questions, now):
    index = MemoryIndex([r for r in rows if not faded(r, now)])
    for group, query, expected in questions:
        for label, hits in (("原检索", recall(index, query, now)), ("新检索", select(rows, query, now))):
            found = [h["row"]["id"] for h in hits]
            yield dict(group=group, query=query, mode=label, hits=found, expected=sorted(expected),
                       ok=bool(set(expected).intersection(found)) if expected else not found,
                       first=found[0] in expected if found else not expected)


def credentials():
    load_local_env(ROOT / ".env")
    key = os.environ.get("DASHSCOPE_API_KEY")
    if not key:
        raise SystemExit("缺少 DASHSCOPE_API_KEY")
    with (ROOT / "config/providers.toml").open("rb") as f:
        return key, tomllib.load(f)


async def live(now, choice):
    key, config = credentials()
    llm = config["llm"]
    model = llm["dialogue_lab"]["challenger" if choice == "qwen4" else "baseline"]
    voice = dialogue_profiles(ROOT, {"ANNIE_ASYNC_MIND": "1"})["annie"]["dialogue_voice"]
    facts = ["用户养了一只橘猫叫豆包。", "用户对芒果过敏。", "用户早餐喝不加糖的美式。", "用户周末常去打羽毛球。"]
    rows = [dict(id=i, text=v, kind="semantic", status="active", version=1,
                 source_created_ms=now-DAY) for i, v in enumerate(facts)]
    index = MemoryIndex(rows)
    questions = ["我家宠物叫什么？", "我买个水果拼盘，有没有什么要避开的？",
                 "还记得我平时做什么运动吗？", "美式用英语怎么说？"]
    async with httpx.AsyncClient(timeout=15, trust_env=False, proxy=cloud_proxy()) as client:
        for i, query in enumerate(questions):
            arms = [("原检索", recall(index, query, now)), ("新检索", select(rows, query, now))]
            for mode, hits in arms[::1 if i % 2 == 0 else -1]:
                data = messages(voice, query, [], memory=render(hits, now), evidence=choice == "qwen4")
                result = await stream_text(client, llm["chat_completions_url"], key, model, data,
                                           thinking=False, temperature=0.2)
                print(json.dumps(dict(model=model, mode=mode, query=query, **result,
                                      facts=[h["row"]["text"] for h in hits]), ensure_ascii=False), flush=True)


async def session(choice):
    """No hardware or production ledger. Use the normal worker with a shorter idle period."""
    from annie_core import RobotConfig
    from annie_runtime import HarborRuntime

    key, config = credentials()
    opts = {"DASHSCOPE_API_KEY": key, "ANNIE_ASYNC_MIND": "1", "ANNIE_MIND_TEXT": choice}
    socket = runpy.run_path(str(ROOT / "tests" / "test_phase5.py"))["FakeSocket"]
    tmp = ROOT / "var/tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp, prefix="mind-session-") as folder:
        rt = HarborRuntime(
            [RobotConfig("probe", room_id="roomv2")], Path(folder) / "probe.db",
            realtime_key="fake", realtime_socket_factory=socket, persona_profiles=dialogue_profiles(ROOT, opts),
            mind_factory=mind_factory(config["llm"], opts), memory_key=key,
            memory_base_url=config["llm"]["base_url"], memory_chat_model=config["memory"]["model"],
            memory_idle_seconds=32)
        client = rt.realtime["probe"]
        events = client.subscribe()

        def report(event):
            if event["kind"] in {"mind.ready", "mind.skipped", "llm.request_started", "memory.recall.failed"}:
                keep = ("kind", "model", "cue_used", "recall_ms", "recalled", "thinking", "elapsed_ms", "reason")
                print(json.dumps({k: event[k] for k in keep if k in event}, ensure_ascii=False), flush=True)

        async def say(text):
            started = time.perf_counter()
            await rt.realtime_text("probe", "/mind " + text)
            async with asyncio.timeout(12):
                while True:
                    event = await events.get()
                    if event["kind"] == "turn.done":
                        break
                    report(event)
            print(json.dumps(dict(query=text, reply=event["text"], status=event["status"],
                                  first_ms=event["first_text_ms"], total_ms=round((time.perf_counter()-started)*1000)),
                             ensure_ascii=False), flush=True)
            if event["status"] != "completed":
                raise RuntimeError("文字模型没有完成回复")
            await client.robot.ledger.flush()

        try:
            await rt.start()
            async with asyncio.timeout(5):
                while not client.ready:
                    await asyncio.sleep(.01)
            for line in ("我家养了一只橘猫叫豆包，每天早上都踩我脸叫我起床。", "它还会把我闹钟拍倒，今天害我迟到了。"):
                await say(line)
                # The harness spaces out stimuli so both background stages can be observed.
                if client.mind.job:
                    await asyncio.wait_for(client.mind.job, 40)
                while not events.empty():
                    report(events.get_nowait())
            async with asyncio.timeout(75):
                while not rt.memory.consolidations["probe"]:
                    await asyncio.sleep(.2)
            print(json.dumps(rt.memory.consolidations["probe"][0], ensure_ascii=False))
            client.mind.invalidate()
            await say("我家的宠物叫什么？")
            print(json.dumps(rt.memory.insight("probe")["recalls"][:1], ensure_ascii=False))
        finally:
            client.unsubscribe(events)
            await rt.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--model", choices=("deepseek", "qwen4"), default="deepseek")
    parser.add_argument("--detail", action="store_true")
    parser.add_argument("--session", action="store_true", help="配合 --live 跑临时库三轮，自动整理后清空短期上下文")
    args = parser.parse_args()
    if args.session:
        if not args.live:
            parser.error("--session 会调用真实模型，需要 --live")
        return asyncio.run(session(args.model))
    now = time.time_ns() // 1000000
    for name, rows, questions in samples(now):
        results = list(compare(rows, questions, now))
        for mode in ("原检索", "新检索"):
            arm = [r for r in results if r["mode"] == mode]
            print(name, mode, "召回或正确保持安静", sum(r["ok"] for r in arm), "/", len(arm),
                  "首条正确或保持安静", sum(r["first"] for r in arm),
                  "无关时误触发", sum(not r["expected"] and not r["ok"] for r in arm))
        if args.detail:
            for row in results:
                print(json.dumps(row, ensure_ascii=False))
    if args.live:
        asyncio.run(live(now, args.model))


if __name__ == "__main__":
    main()
