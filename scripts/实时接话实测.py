"""使用真实 Realtime 长连接，用固定的轮间隔检验轮后建议能否及时到达。仅 --live 联网。"""

import argparse
import asyncio
import json
import os
import tempfile
import time
import tomllib
from pathlib import Path

from annie_core import RobotConfig
from annie_runtime import HarborRuntime
from annie_runtime.__main__ import dialogue_profiles, director_factory, load_local_env
from annie_runtime.voice_director import PROMPTS
from 传感现场回放 import ROOT, press
from 实时性格对照 import style

SOURCE = "room:roomv2:main-event"


async def dialogue(args, folder):
    load_local_env(ROOT / ".env")
    cfg = tomllib.loads((ROOT / "config/providers.toml").read_text())
    env = {"DASHSCOPE_API_KEY": os.environ["DASHSCOPE_API_KEY"],
           "ANNIE_REALTIME_DIRECTOR": args.mode, "ANNIE_DIRECTOR_STYLE": args.style}
    profiles = dialogue_profiles(ROOT, env)
    if args.persona:
        profiles["annie"] = style(args.persona)
    rt = HarborRuntime(
        [RobotConfig("a", room_id="roomv2")], folder / "test.db",
        realtime_key=env["DASHSCOPE_API_KEY"], realtime_model=cfg["realtime"]["model"],
        inner_life_enabled=True, persona_profiles=profiles, director_factory=director_factory(cfg["llm"], env),
    )
    rt.bind_input_source(SOURCE, ["a"])
    c = rt.realtime["a"]
    events = c.subscribe()
    director = c.director
    steps = [(0, "一会儿我拍你一下，就算咱俩成交，别让他们听出来。"),
             (args.gap, press(4)),
             (1, "咱俩比赛，谁先冷场谁请客。"),
             (.2, "少来，冷场那十秒你也有一半责任。")]
    if args.style == "dialogue":
        steps = [
            (0, "今天我赢了三局桌游，你说过输家要听赢家使唤的。"),
            (args.gap, "那你这输家先夸夸赢家，不许夸得像颁奖词。"),
            (args.gap, "其实今天桌游是最后一局，陪我玩的那个人明天就搬走了。"),
            (.2, "我不想听安慰，就想让你知道。"),
            (1, "等会儿我拍你肩膀，你就祝我明天面试顺利。"),
            (args.gap, press(4)),
        ]
    try:
        await rt.start()
        async with asyncio.timeout(25):
            while not c.ready:
                await asyncio.sleep(.02)
        previous = time.perf_counter()
        for gap, item in steps:
            await asyncio.sleep(gap)
            hint = director.hint
            confirmed = bool(hint and hint in (c.prompt_snapshot or {}).get("instructions", ""))
            used_before = director.stats["used"]
            direction = director.direction
            start = time.perf_counter()
            sample = dict(mode=args.mode, style=args.style, persona=c.active_persona_profile()["label"],
                          gap_ms=round((start-previous)*1000), item=item, confirmed=confirmed,
                          advice=hint.strip(), cue=vars(director.cue) if director.cue else None, prep_ms=None,
                          direction=vars(direction) if direction else None)
            if isinstance(item, str):
                await rt.realtime_text("a", item)
                hint = director.hint
                sample["advice"] = hint.strip()
            else:
                rt.dispatch_room_event(SOURCE, item)
            async with asyncio.timeout(30):
                while True:
                    event = await events.get()
                    if event["kind"] == "director.ready":
                        sample["prep_ms"] = event["elapsed_ms"]
                    if event["kind"] == "text.delta" and event["delta"].strip() and "first_ms" not in sample:
                        sample["confirmed_at_first"] = bool(
                            hint and hint in (c.prompt_snapshot or {}).get("instructions", ""))
                        sample.setdefault("first_ms", round(1000 * (time.perf_counter()-start)))
                    if event["kind"] == "turn.done":
                        previous = time.perf_counter()
                        sample.update(total_ms=round(1000 * (previous-start)), answer=event["text"],
                                      status=event["status"], stats=dict(director.stats),
                                      applied=director.stats["used"] > used_before)
                        print(json.dumps(sample, ensure_ascii=False), flush=True)
                        break
    finally:
        c.unsubscribe(events)
        await rt.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--mode", choices=["quick", "deep", "solo"], default="deep")
    parser.add_argument("--style", choices=list(PROMPTS), default="conditional")
    parser.add_argument("--persona", type=Path)
    parser.add_argument("--gap", type=float, default=9)
    args = parser.parse_args()
    tmp = ROOT / "var/tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp, prefix="live-director-") as folder:
        asyncio.run(dialogue(args, Path(folder)))


if __name__ == "__main__":
    main()
