"""固定前文的文字盲评与交互试聊。默认离线，--live 才加载本机密钥并调用模型。"""

import argparse
import asyncio
import json
import math
import os
import random
import statistics
import time
import tomllib
from pathlib import Path

import httpx
from annie_adapters.dialogue_bench import score_replies, stream_realtime, stream_text
from annie_adapters.diary_summary import DiarySummarizer
from annie_adapters.net import cloud_proxy
from annie_adapters.realtime import DEFAULT_URL, realtime_url
from annie_brain.alice_aliveness import (
    PaletteMood,
    authentic_register_hint,
    parse_thought_reply,
    render_alice_card,
    thought_request,
)
from annie_brain.dialogue_voice import EXPRESSION, imported_voice, shared_hint, text_messages
from annie_brain.persona import session_instructions
from annie_runtime.__main__ import dialogue_profiles, load_local_env
from annie_runtime.inner_life import ALICE_THOUGHT_TIMEOUT_SECONDS
from annie_runtime.realtime import CURRENT_TURN_RULE, visual_instructions
from 对话盲评题库 import CASES, build_judge_prompt, check

ROOT = Path(__file__).resolve().parents[1]
ARMS = {
    "A": "Realtime 原版", "B": "Realtime 原版加熟人用语和表达提示",
    "C": "Realtime 新版", "D": "DeepSeek 短画像",
    "E": "DeepSeek 新版", "F": "Qwen4 新版", "G": "Qwen4 新版开深度思考",
}
# d5a1b2a 的 saying.portrait 与机灵性格节选。只比较文字画像，不索取额外独白。
SHORT = (
    "你叫小安妮，是固定在展台桌面上的半身机器人姑娘。有脸有嘴有眉眼，会笑会皱眉会脸红；"
    "看得见面前的人，被碰到哪儿都知道，闻得到有味道但分不出是什么；没有手，走不了，不吃不喝，分不出冷热。\n"
    "你脑子转得快，好奇心重，喜欢有人来跟你说话，谁来了都想多聊两句、多打听一点。爱面子又嘴硬："
    "被夸了嘴上不认、心里偷着乐，熟人突然认真起来你反倒卡壳。爱逗人，熟了就拆台、翻旧账，"
    "可心是热的：真看出对方累了、难过了，就收起玩笑陪着，不讲道理也不急着出主意。"
    "被敷衍会直接说出来，被骂当场就不高兴，过几句气消了也就算了。对你好的人你会偏心，"
    "人家要走还有点舍不得。被问喜欢哪个就选一个，猫派。\n"
    "你只说真发生过的事：没看见就说没看见，记不清就让对方提醒。你说话就是面对面聊天，短短一两句，"
    "想到哪说到哪，惦记的事会接着问；叫你讲故事、讲笑话，就痛快讲完整，别光起个头。对方说哪种话你就用哪种话。\n"
)


def prompts(template=None, style="annie"):
    original_id = style
    original = dialogue_profiles(ROOT, {})
    new = dialogue_profiles(ROOT, {"ANNIE_DIALOGUE_LAB": "1"})
    old = session_instructions(style, original, {})[0]
    if template:
        from annie_brain.maiprompt import load_maiprompt

        profile = load_maiprompt(template)
        style = "mai-custom"
        new[style] = dict(profile, dialogue_voice=imported_voice(profile))
    return old, session_instructions(style, new, {})[0], new[style]["dialogue_voice"], original_id


def messages_for(arm, case, prompts, *, compact=False):
    old, new, voice, original_id = prompts
    if compact:
        return text_messages(voice, case["user"], case["history"], facts=case["facts"],
                             habit=case["habit"], new_visitor=case.get("new_visitor", False))
    if arm in ("A", "B"):
        line, _ = authentic_register_hint(
            PaletteMood(), scope="bench", now_ms=1, turn_seq=len(case["history"]), style_id=original_id)
        system = old + CURRENT_TURN_RULE + render_alice_card(register_line=line)
        if arm == "B":
            system += EXPRESSION + shared_hint(case["habit"])
    elif arm == "D":
        system = SHORT
    else:
        system = new + CURRENT_TURN_RULE + shared_hint(case["habit"])
    if arm != "D":
        system = visual_instructions(system, "")
    if case["facts"]:
        system += "\n【现场事实】" + case["facts"]
    messages = [{"role": "system", "content": system}]
    for question, reply in case["history"]:
        messages.extend([{"role": "user", "content": question},
                         {"role": "assistant", "content": reply}])
    return [*messages, {"role": "user", "content": case["user"]}]


def anonymous(case, replies):
    order = sorted(replies)
    random.Random("annie-1229-" + case["id"]).shuffle(order)
    codes = {str(i): arm for i, arm in enumerate(order, start=1)}
    return codes, build_judge_prompt(case, {k: replies[v] for k, v in codes.items()})


def validate_scores(codes, scores):
    if not isinstance(scores, dict) or codes.keys() != scores.keys():
        raise ValueError("评分缺项")
    result = {}
    for code, arm in codes.items():
        row = scores[code]
        if not isinstance(row, dict) or any(
            type(row.get(k)) is not int or not 1 <= row[k] <= 5 for k in ("natural", "smart")
        ):
            raise ValueError("评分超出范围")
        result[arm] = {k: row[k] for k in ("natural", "smart")}
    return result


def error_label(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


class Lab:
    def __init__(self, client, cfg, key, voices, *, compact=False):
        self.compact = compact
        self.client, self.key, self.voices = client, key, voices
        self.rt = realtime_url(DEFAULT_URL, cfg["realtime"]["model"])
        self.url = cfg["llm"]["chat_completions_url"]
        self.models = cfg["llm"]["dialogue_lab"]

    async def generate(self, arm, case):
        messages = messages_for(arm, case, self.voices, compact=self.compact)
        try:
            async with asyncio.timeout(35):
                if arm in "ABC":
                    result = await stream_realtime(self.rt, self.key, messages)
                else:
                    model = self.models["challenger" if arm in "FG" else "baseline"]
                    result = await stream_text(self.client, self.url, self.key, model, messages,
                                               thinking=arm == "G")
        except (TimeoutError, OSError, httpx.HTTPError, ValueError, RuntimeError, KeyError) as exc:
            return {"error": error_label(exc)}
        return {**result, "correct": check(case, result["text"])}

    async def panel(self, case, arms):
        order = list(arms)
        random.Random(case["id"]).shuffle(order)
        rows = {}
        for arm in order:
            rows[arm] = await self.generate(arm, case)
        replies = {a: r["text"] for a, r in rows.items() if "text" in r}
        result = {"id": case["id"], "rows": rows}
        if len(replies) >= 2:
            codes, prompt = anonymous(case, replies)
            try:
                async with asyncio.timeout(35):
                    raw = await score_replies(self.client, self.url, self.key,
                                              self.models["judge"], *prompt)
                    result["scores"] = validate_scores(codes, raw)
            except (TimeoutError, OSError, httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
                result["judge_error"] = error_label(exc)
        return result

    async def chat(self, arm):
        history = []
        print(ARMS[arm], "输入空行退出，/new 清空前文。文字会发送给所选模型。")
        while True:
            try:
                text = input("你 > ").strip()
            except EOFError:
                return
            if not text:
                return
            if text == "/new":
                history.clear()
                continue
            row = await self.generate(arm, {"history": history, "user": text, "facts": "",
                                            "habit": "", "id": "chat"})
            if "error" in row:
                print("请求失败", row["error"])
                continue
            print("安妮 >", row["text"], f"（首字 {row['first_ms']} ms，完整 {row['total_ms']} ms）")
            history = [*history[-7:], (text, row["text"])]


def summary(panels, arms):
    stats = {}
    for arm in arms:
        all_rows = [p["rows"][arm] for p in panels]
        rows = [r for r in all_rows if "text" in r]
        # Judge only matched panels, and keep constrained answers out of the conversational score.
        scores = [p["scores"][arm] for p in panels
                  if set(p.get("scores", {})) == set(arms) and p["rows"][arm]["correct"] is None]
        hard = [r["correct"] for r in rows if r["correct"] is not None]
        data = {"ok": len(rows), "failed": len(all_rows) - len(rows), "judged": len(scores),
                "correct": sum(hard), "answered_objective": len(hard)}
        for metric in ("first_ms", "total_ms"):
            if rows:
                vals = sorted(r[metric] for r in rows)
                data[metric] = [statistics.median(vals), vals[math.ceil(len(vals) * .95) - 1]]
        if scores:
            for k in ("natural", "smart"):
                data[k] = round(statistics.mean(s[k] for s in scores), 2)
        stats[arm] = data
    return stats


async def measure_background(llm, key, cases):
    """Replay only completed exchanges. Never retain the contents of a thought."""
    models = [llm["main"]["model"], llm["dialogue_lab"]["challenger"]]
    samples = {model: [] for model in models}
    clients = [DiarySummarizer(key, model=m, base_url=llm["base_url"], timeout_ms=5000)
               for m in models]
    try:
        for i, case in enumerate(c for c in cases if c["history"]):
            prompt = thought_request(*case["history"][-1])
            for j in (i % 2, 1 - i % 2):
                start = time.perf_counter()
                try:
                    async with asyncio.timeout(ALICE_THOUGHT_TIMEOUT_SECONDS):
                        raw = await clients[j].complete(*prompt, max_tokens=110)
                        status = "ok" if parse_thought_reply(raw) else "invalid"
                except (TimeoutError, OSError, httpx.HTTPError, ValueError, KeyError) as exc:
                    status = error_label(exc)
                samples[models[j]].append({"id": case["id"], "status": status,
                                           "ms": round(1000 * (time.perf_counter() - start))})
    finally:
        for client in clients:
            await client.close()
    return samples


async def run(args):
    cfg = tomllib.loads((ROOT / "config/providers.toml").read_text(encoding="utf-8"))
    voices = prompts(args.template, args.style)
    cases = CASES[:args.limit]
    if not args.live:
        print("离线检查通过，未调用模型。", len(cases), "题", args.arms, "提示字数", *map(len, voices[:2]))
        return
    load_local_env(ROOT / ".env")
    key = os.environ.get("DASHSCOPE_API_KEY")
    if not key:
        raise SystemExit("缺少 DASHSCOPE_API_KEY")
    if args.background:
        print(json.dumps(await measure_background(cfg["llm"], key, cases), ensure_ascii=False))
        return
    async with httpx.AsyncClient(timeout=35, trust_env=False, proxy=cloud_proxy()) as client:
        lab = Lab(client, cfg, key, voices, compact=args.compact)
        if args.chat:
            return await lab.chat(args.chat)
        gate = asyncio.Semaphore(3)

        async def sample(case):
            async with gate:
                panel = await lab.panel(case, args.arms)
                print(json.dumps(panel, ensure_ascii=False), flush=True)
                return panel

        panels = await asyncio.gather(*(sample(case) for case in cases))
        print(json.dumps({"summary": summary(panels, args.arms)}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="确实发送题目和选定的性格内容")
    parser.add_argument("--arms", default="ABCDEFG", help=str(ARMS))
    parser.add_argument("--limit", type=int, choices=range(1, len(CASES) + 1), default=len(CASES))
    parser.add_argument("--compact", action="store_true", help="C E F G 使用独立短版，换人即丢弃前文")
    parser.add_argument("--template", type=Path, help="C E F G 共用的 MaiPrompt 性格文件")
    parser.add_argument("--style", default="annie", choices=tuple(dialogue_profiles(ROOT, {})))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--chat", choices=tuple(ARMS), help="本机文字对话，不写入机器人记忆")
    mode.add_argument("--background", action="store_true", help="只测异步独白的时限与可解析性")
    args = parser.parse_args()
    if not args.arms or set(args.arms) - ARMS.keys() or len(set(args.arms)) != len(args.arms):
        parser.error("--arms 要用不重复的 A 到 G")
    selected = args.chat or args.arms
    if args.compact and (args.background or set(selected) - set("CEFG")):
        parser.error("--compact 请搭配 --arms CEFG 或其中一个 --chat 组")
    if args.style != "annie" and ("D" in selected or args.background):
        parser.error("D 和后台独白基准固定使用机灵。测其他性格请用 --arms ABCEFG")
    if args.template and (args.background or not set(selected) & set("CEFG")):
        parser.error("导入的性格只用于 C E F G 组")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
