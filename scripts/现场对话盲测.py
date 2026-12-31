"""在隔离的 Room 回放上盲测下一句。默认只做离线路由，--live 才调用模型。"""

import argparse
import asyncio
import json
import os
import random
import sys
import tomllib

import httpx
from annie_adapters.dialogue_bench import score_replies, stream_realtime, stream_text
from annie_adapters.net import cloud_proxy
from annie_adapters.realtime import DEFAULT_URL, realtime_url
from annie_brain.dialogue_voice import SITUATED_TALK, situated_messages, text_messages
from annie_runtime.__main__ import dialogue_profiles, load_local_env
from 传感现场回放 import ROOT, SCENES, replay
from 传感盲评 import build_panel, validate_panel

ARMS = {
    "R0": "Realtime 原版", "R1": "Realtime 现场版",
    "D1": "DeepSeek 现场版", "Q0": "Qwen4 原短版",
    "Q1": "Qwen4 现场版", "Q2": "Qwen4 现场版·深度思考",
}


def messages(arm, event, voice):
    if event["silent"]:
        raise ValueError("未获准发言")
    if arm == "R0":
        system = event["instructions"]
        if event["change"]:
            system += "\n已换访客。当前访客没有之前的对话。"
        result = [{"role": "system", "content": system}]
        for user, answer in event["original_history"]:
            result.extend([{"role": "user", "content": user}, {"role": "assistant", "content": answer}])
        return [*result, {"role": "user", "content": event["actual"]}]
    if arm == "Q0":
        return text_messages(voice, event["actual"], event["history"],
                             facts=event["visual"] + event["hint"], new_visitor=event["change"])
    current = event["trace"][-1]["fact"] if event["external"] else event["current"]
    return situated_messages(voice, current, event["history"], visual=event["visual"],
                             inner=event["hint"], external=event["external"],
                             new_visitor=event["change"])


def to_judge(event):
    return {"眼前画面": event["visual"], "前文（对方或刺激，安妮已说）": event["before"],
            "当前": event["current"], "换人": event["change"], "熟人曾说": event["learned"],
            "关注点": event["focus"]}


def grade(score):
    return (2 * score["natural"] + score["smart"] + score["grounded"]) / 4


def error_label(exc):
    return f"HTTP {exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__


class Run:
    def __init__(self, cfg, client, key):
        self.client, self.key = client, key
        self.url = cfg["llm"]["chat_completions_url"]
        lab = cfg["llm"]["dialogue_lab"]
        self.judge = lab["judge"]
        self.models = {arm: (cfg["realtime"]["model"] if arm.startswith("R") else
                            lab["baseline"] if arm.startswith("D") else lab["challenger"])
                       for arm in ARMS}
        self.voice = dialogue_profiles(ROOT, {"ANNIE_DIALOGUE_LAB": "1"})["annie"]["dialogue_voice"]
        self.gate = asyncio.Semaphore(3)

    async def generate(self, arm, event):
        model = self.models[arm]
        data = messages(arm, event, self.voice)
        try:
            async with asyncio.timeout(40):
                if arm.startswith("R"):
                    reply = await stream_realtime(realtime_url(DEFAULT_URL, model), self.key, data)
                else:
                    reply = await stream_text(self.client, self.url, self.key, model, data,
                                              thinking=arm == "Q2")
        except (TimeoutError, OSError, ValueError, RuntimeError, httpx.HTTPError, KeyError) as exc:
            return {"error": error_label(exc)}
        return reply

    async def panel(self, event, index):
        row = {k: v for k, v in event.items() if k not in ("instructions", "original_history", "history")}
        if event["silent"]:
            return row
        async with self.gate:
            order = list(ARMS)
            random.Random(3281 + index).shuffle(order)
            replies = {}
            for arm in order:
                replies[arm] = await self.generate(arm, event)
            row["replies"] = replies
            valid = {a: r["text"] for a, r in replies.items() if "text" in r}
            if valid:
                codes, prompt = build_panel(to_judge(event), valid, seed=15073 + index)
                try:
                    async with asyncio.timeout(45):
                        raw = await score_replies(self.client, self.url, self.key, self.judge, *prompt)
                        row["scores"] = validate_panel(codes, raw)
                except (TimeoutError, OSError, ValueError, httpx.HTTPError, KeyError, IndexError) as exc:
                    row["judge_error"] = error_label(exc)
            print(f"{index + 1}. {event['key']} 生成 {len(valid)} 评分 {len(row.get('scores', {}))}",
                  file=sys.stderr, flush=True)
            return row


async def main(live):
    cfg = tomllib.loads((ROOT / "config/providers.toml").read_text())
    events = [await replay(scene) for scene in SCENES]
    if not live:
        for e in events:
            print(e["key"], e["title"], e["current"], e["silent"] or "获准发言")
        return
    load_local_env(ROOT / ".env")
    key = os.environ.get("DASHSCOPE_API_KEY")
    if not key:
        raise SystemExit("缺少 DASHSCOPE_API_KEY")
    async with httpx.AsyncClient(timeout=40, trust_env=False, proxy=cloud_proxy()) as client:
        run = Run(cfg, client, key)
        rows = await asyncio.gather(*(run.panel(event, i) for i, event in enumerate(events)))
        print(json.dumps({"models": run.models, "arms": ARMS, "judge": run.judge,
                          "prompt": SITUATED_TALK, "voice": run.voice, "rows": rows}, ensure_ascii=False))
        if any(not r["silent"] and len(r.get("scores", {})) != len(ARMS) for r in rows):
            raise SystemExit("有缺失样本，检查输出中的 error 或 judge_error，不作零分处理")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="发送模拟对话给已配置的模型及匿名评委")
    asyncio.run(main(parser.parse_args().live))
