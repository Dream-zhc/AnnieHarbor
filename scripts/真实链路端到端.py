"""不用机器人，把一整轮对话真跑一遍：合成的用户语音 → 听写 → 她想、她说 → 合成 → 播放回执。

脚本自己当 Room、当说话的人、当会回报播放进度的喇叭，中间是照常启动的主程序和真实的阿里云接口。
量的是用户感觉得到的那一段：最后一个字说完，到她出声。换模型、改提示词、换网络之后跑一遍就有数。

用法：
  uv run --locked python scripts/真实链路端到端.py                      # 默认脚本“日常”
  uv run --locked python scripts/真实链路端到端.py --script 骂 --label 现场网络
  uv run --locked python scripts/真实链路端到端.py --script 难过        # 看聪明模型赶不赶得上，再调 heavy_wait_ms
  uv run --locked python scripts/真实链路端到端.py --env ANNIE_SPEAKING_MODEL_ENABLED=0   # 让实时模型自己说，对比用
读根目录 .env 里的密钥，不打印；会产生少量费用（每轮约 1 次实时回答、1～2 次文本模型、1～2 次合成）。
不碰正式的数据库和 Room：主程序用一份临时配置，跑完删掉。
结果在 var/tmp/真实链路/<标签>.json（每轮时间、全部事件）、.wav（两个人的声音按真实时间叠在一起，可以直接听）、.log。
"""

import argparse
import asyncio
import base64
import json
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
import wave
from hashlib import sha1
from pathlib import Path

import numpy as np
from websockets.asyncio.server import serve

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "var/tmp/真实链路"
ROBOT, ROOM = "annie-a", "roomv2"
MIC_RATE, TTS_RATE = 16000, 24000
FRAME = 640  # 20 ms of 16 kHz mono int16
TOUCHES = {"额头": 1, "鼻子": 2, "脸颊": 3, "肩膀": 4}
SCRIPTS = {
    "日常": ["小安妮，在干嘛呢？", "我刚开完会，累死了。", "你说我要不要辞职？", "行，听你的。"],
    "骂": ["小安妮，你好呀。", "你是不是有点傻？", "真没用，一天能干嘛。", "行了行了，我逗你呢，对不起。"],
    "倾诉": ["小安妮，我今天被裁员了。", "干了五年，说走就走。", "你说我是不是挺没用的？", "行，跟你说完好点了。"],
    "难过": ["你这脑袋是不是进水了？", "其实我爸昨天晚上住院了，我一晚上没睡。",
           "我家那狗上周也走了，十三岁。", "不说这个了，你给我讲个笑话吧。"],  # 中间两句该由聪明模型来说
    "约定": ["待会儿我拍你肩膀，你就大声喊生日快乐。", "他还没到，先聊会儿，你无聊不？", ("摸", "肩膀"), ("摸", "额头")],
    "摸": ["小安妮，你好呀。", ("摸", "额头"), "你干嘛这个表情？", ("摸", "鼻子"), "好好好，不碰了。"],
    "打断": ["小安妮，你给我讲个长一点的故事吧。", ("插话", 2.5, "等一下，先别讲了，我想问你个事。"), "你是猫派还是狗派？"],
    "旁人": ["小安妮，你好呀。", "哎老张，你那个电机调好了没有？", "你把螺丝刀递给我一下。",
           "你刚才听见我跟老张说什么了吗？"],  # 中间两句她不该出声
    "工具": ["小安妮，十分钟以后提醒我喝水。", "你点个头给我看看。", "你说话大声一点。"],
}


def frame(pcm):
    name = b"MIC_AUDIO"
    return len(name).to_bytes(2, "big") + name + pcm


class Room:
    """The Room server's part of the protocol: greet, acknowledge, pass everything on."""

    def __init__(self, on_tts):
        self.peers, self.on_tts = {}, on_tts

    async def handle(self, ws):
        room, channel = ws.request.path.split("?")[0].split("/")[2:4]
        peers = self.peers.setdefault((room, channel), set())
        peers.add(ws)
        await ws.send(json.dumps({
            "type": "WELCOME", "ok": True, "room": room, "robotId": channel, "clientId": f"c{id(ws)}",
            "size": len(peers), "subscriptions": [],
            "catalog": [{"type": "MIC_AUDIO"}] if channel == "reb_mic" else []}))
        try:
            async for raw in ws:
                message = json.loads(raw) if isinstance(raw, str) else {}
                if message.get("type") == "SUBSCRIBE":
                    types = (message.get("data") or {}).get("types") or ["*"]
                    await ws.send(json.dumps({"type": "ACK", "subscriptions": types,
                                              "data": {"what": "subscribed", "subscriptions": types}}))
                    continue
                if room == ROOM and channel == "reb_tts" and message.get("type") == "tts":
                    self.on_tts(message["data"])
                for peer in list(peers - {ws}):
                    await peer.send(raw)
        except Exception:  # a client left in mid-sentence; the others go on
            pass
        finally:
            peers.discard(ws)

    async def cast(self, channel, message):
        raw = message if isinstance(message, bytes) else json.dumps(message, ensure_ascii=False)
        for peer in list(self.peers.get((ROOM, channel), ())):
            try:
                await peer.send(raw)
            except Exception:
                pass


class Speaker:
    """Plays in real time and reports its sample cursor, like the robot's speaker."""

    def __init__(self):
        self.room = self.current = None
        self.lines, self.quiet = [], asyncio.Event()
        self.quiet.set()

    def on_tts(self, data):
        turn, line = data["conversation_id"], self.current
        if data.get("stop"):
            if line and line["turn"] == turn:
                line["stop"] = True
            return
        if line is None or line["turn"] != turn:
            line = self.current = {"turn": turn, "epoch": data["stream_epoch"], "pcm": bytearray(), "text": "",
                                   "first": time.time(), "played": 0, "final": False, "stop": False}
            self.lines.append(line)
            self.quiet.clear()
            line["task"] = asyncio.get_running_loop().create_task(self.play(line))
        line["pcm"] += base64.b64decode(data.get("audio") or "")
        line["text"] = data.get("text") or line["text"]
        line["final"] = line["final"] or bool(data.get("stream_final"))

    async def play(self, line):
        seq = 0

        async def tell(kind, samples):
            nonlocal seq
            seq += 1
            await self.room.cast("reb_main", {
                "type": f"tts.playback.{kind}", "ts": time.time_ns() // 1_000_000,
                "data": {"protocol_version": 1, "conversation_id": line["turn"], "stream_epoch": line["epoch"],
                         "played_sample_count": samples, "sample_rate": TTS_RATE, "seq": seq,
                         "source": "speaker", "playback_id": f"p-{line['turn'][:24]}-{line['epoch']}"}})
        await asyncio.sleep(.08)
        started = time.monotonic()
        line["start"] = time.time()
        await tell("started", 0)
        while not line["stop"]:
            await asyncio.sleep(.1)
            total = len(line["pcm"]) // 2
            line["played"] = min(total, int((time.monotonic() - started) * TTS_RATE))
            if line["final"] and line["played"] >= total:
                await tell("drained", total)
                break
            await tell("progress", line["played"])
        else:
            await tell("stopped", line["played"])
        if self.current is line:
            self.quiet.set()


class Person:
    """An open microphone: room noise all the time, and words when there is something to say."""

    def __init__(self, room):
        self.room, self.queue, self.sent = room, bytearray(), bytearray()
        self.noise, self.done_at = np.random.default_rng(3), None

    async def run(self):
        started, count = time.monotonic(), 0
        while True:
            if len(self.queue) >= FRAME:
                pcm = bytes(self.queue[:FRAME])
                del self.queue[:FRAME]
                if len(self.queue) < FRAME:
                    self.queue.clear()
                    self.done_at = time.time()
            else:
                pcm = self.noise.normal(0, 24, FRAME // 2).astype(np.int16).tobytes()
            self.sent += pcm
            await self.room.cast("reb_mic", frame(pcm))
            count += 1
            await asyncio.sleep(max(0, started + count * .02 - time.monotonic()))

    async def say(self, pcm):
        self.done_at = None
        self.queue += pcm
        while self.done_at is None:
            await asyncio.sleep(.02)
        return self.done_at


async def voice_lines(texts):
    """The user's lines, synthesized once and kept in var/tmp."""
    from annie_adapters.tts import DEFAULT_URL, QwenTtsSocket, command, task_id

    voice = tomllib.loads((ROOT / "config/providers.toml").read_text("utf-8"))["tts"]["qwen_audio"]["voice"]
    folder = OUT / "用户语音"
    folder.mkdir(parents=True, exist_ok=True)
    lines = {}
    for text in texts:
        path = folder / f"{sha1(text.encode()).hexdigest()[:12]}.pcm"
        if not path.exists():
            socket = await QwenTtsSocket(os.environ.get("ANNIE_TTS_URL") or DEFAULT_URL,
                                         os.environ["DASHSCOPE_API_KEY"]).open()
            task, pcm = task_id(), bytearray()
            try:
                await socket.send(command("run-task", task, voice=voice, sample_rate=MIC_RATE, language_hint="zh"))
                while True:
                    item = await asyncio.wait_for(socket.recv(), 25)
                    if isinstance(item, bytes):
                        pcm += item
                        continue
                    event = (item.get("header") or {}).get("event")
                    if event == "task-started":
                        await socket.send(command("continue-task", task, text=text))
                        await socket.send(command("finish-task", task))
                    elif event == "task-finished":
                        break
                    elif event == "task-failed":
                        raise SystemExit(f"用户语音没合成出来：{(item.get('header') or {}).get('error_code')}")
            finally:
                await socket.close()
            samples = np.frombuffer(bytes(pcm), np.int16)
            loud = np.flatnonzero(np.abs(samples.astype(np.int32)) > 600)
            path.write_bytes(samples[max(0, loud[0] - 800):loud[-1] + 320].tobytes())
        lines[text] = path.read_bytes()
    return lines


def ask(port, path):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}/api/robots/{ROBOT}{path}", timeout=3) as reply:
        return json.load(reply)


def start_program(folder, port, room_port, extra, log):
    shutil.copytree(ROOT / "config", folder / "config")
    shutil.copytree(ROOT / "web/dist", folder / "web/dist")
    (folder / "var/logs").mkdir(parents=True)
    rooms = folder / "config/rooms.toml"
    rooms.write_text(re.sub(r'ws://[^/"]+', f"ws://127.0.0.1:{room_port}", rooms.read_text("utf-8")), "utf-8")
    env = {**os.environ, "ANNIE_TTS_ENABLED": "1", "ANNIE_WAKEWORD_ENABLED": "0", "ANNIE_MAAI_ENABLED": "0",
           "ANNIE_DATABASE": "var/e2e.db", **dict(item.split("=", 1) for item in extra)}
    return subprocess.Popen([sys.executable, "-m", "annie_runtime", "--root", str(folder), "--port", str(port)],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)


async def converse(args, folder, log):
    script = SCRIPTS[args.script]
    said = await voice_lines([step if isinstance(step, str) else step[2]
                              for step in script if isinstance(step, str) or step[0] == "插话"])
    speaker = Speaker()
    room = speaker.room = Room(speaker.on_tts)
    person, rows, events, cursor = Person(room), [], [], 0

    async def watch():
        nonlocal cursor
        while True:
            try:
                batch = await asyncio.to_thread(ask, args.port, f"/realtime/events?after={cursor}")
                events.extend(batch["events"])
                cursor = batch["latest"]
            except OSError:
                pass
            await asyncio.sleep(.05)

    async with serve(room.handle, "127.0.0.1", args.port + 1, max_size=2 ** 24):
        program = start_program(folder, args.port, args.port + 1, args.env, log)
        jobs = []
        try:
            for _ in range(120):
                await asyncio.sleep(.5)
                if program.poll() is not None:
                    raise SystemExit("主程序没起来，看日志")
                try:
                    if (await asyncio.to_thread(ask, args.port, "/wakeword"))["ready"]:
                        break
                except OSError:
                    pass
            else:
                raise SystemExit("一分钟没连上实时模型，看日志")
            jobs = [asyncio.create_task(person.run()), asyncio.create_task(watch())]
            await asyncio.sleep(1.5)
            for index, step in enumerate(script):
                before, following = len(speaker.lines), script[index + 1] if index + 1 < len(script) else None
                if isinstance(step, str):
                    label, ended = step, await person.say(said[step])
                elif step[0] == "插话":
                    await asyncio.sleep(step[1])
                    label, ended = step[2], await person.say(said[step[2]])
                else:
                    label, ended = f"（摸{step[1]}）", time.time()
                    await room.cast("reb_main", {"type": "pressure", "from": "sensor", "ts": time.time_ns() // 1_000_000,
                                                 "data": {"id": TOUCHES[step[1]], "level": 1}})
                until = time.monotonic() + 16
                while len(speaker.lines) == before and time.monotonic() < until:
                    await asyncio.sleep(.02)
                line = speaker.lines[before] if len(speaker.lines) > before else None
                if line is not None and not (isinstance(following, tuple) and following[0] == "插话"):
                    try:
                        await asyncio.wait_for(speaker.quiet.wait(), 60)
                    except TimeoutError:
                        print("  （这一句一分钟没播完）")
                    await asyncio.sleep(1.2)
                rows.append({"user": label, "ended_at": ended, "wait": line and round(line["first"] - ended, 2),
                             "said": line and line["text"]})
                print(f"  {label}\n     → " + (f"{rows[-1]['wait']} 秒开口：{line['text'][:120]}" if line else "没有出声"),
                      flush=True)
            state = await asyncio.to_thread(ask, args.port, "/realtime")
        finally:
            for job in jobs:
                job.cancel()
            os.killpg(program.pid, signal.SIGTERM)
            try:
                await asyncio.to_thread(program.wait, 8)
            except subprocess.TimeoutExpired:
                os.killpg(program.pid, signal.SIGKILL)
    return rows, events, state, mixdown(person, speaker, rows)


def mixdown(person, speaker, rows):
    """Both voices on one timeline, from a second before the first word."""
    mic = np.frombuffer(bytes(person.sent), np.int16).astype(np.float32)
    mic = np.interp(np.arange(len(mic) * 3 // 2) / 1.5, np.arange(len(mic)), mic)
    end = time.time() + 1
    begin = end - 1 - len(mic) / TTS_RATE
    track = np.zeros(int((end - begin + 1) * TTS_RATE), np.float32)
    track[:len(mic)] += mic
    for line in speaker.lines:
        pcm = np.frombuffer(bytes(line["pcm"]), np.int16).astype(np.float32)
        pcm = pcm[:line["played"]] if line["stop"] else pcm
        at = int((line.get("start", line["first"]) - begin) * TTS_RATE)
        pcm = pcm[:max(0, len(track) - at)]
        track[at:at + len(pcm)] += pcm
    skip = max(0, int((rows[0]["ended_at"] - begin - 4) * TTS_RATE)) if rows else 0
    return np.clip(track[skip:], -32767, 32767).astype(np.int16).tobytes()


def report(args, rows, events, state, pcm):
    base = OUT / args.label
    with wave.open(f"{base}.wav", "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(TTS_RATE)
        target.writeframes(pcm)
    Path(f"{base}.json").write_text(json.dumps({"rows": rows, "events": events}, ensure_ascii=False, indent=1), "utf-8")
    waits = [row["wait"] for row in rows if row["wait"] is not None]
    speaking = state.get("speaking_model") or {}
    print(f"\n{args.label}：说完到开口 中位 {statistics.median(waits):.2f} 秒，没出声 {len(rows) - len(waits)}/{len(rows)}"
          if waits else f"\n{args.label}：一句都没出声")
    print(f"实时模型 {state.get('model')}，" + (
        f"说话模型 {speaking['model']}：她说 {speaking['hers']} 句，其中 {speaking.get('smart', 0)} 句由 "
        f"{speaking.get('smart_model')} 想过再说，提前想好 {speaking['ahead']} 句，"
        f"重想 {speaking['again']} 句，实时模型顶上 {speaking['provider']} 句" if speaking else "没有另设说话模型"))
    starts = [event for event in events if event["kind"] == "tts.playback.started"]
    stops = {event.get("turn_id"): event for event in events if event["kind"] == "turn.started"}
    authors = {event.get("turn_id"): event.get("model") for event in events if event["kind"] == "reply.author"}
    gaps = {}
    for start in starts:
        stopped = (stops.get(start.get("turn_id")) or {}).get("speech_stopped_ms")
        if stopped:
            gaps.setdefault(authors.get(start["turn_id"]) or "实时模型", []).append(start["ts_ms"] - stopped)
    for author, waited in gaps.items():
        print(f"云端判定说完之后，到喇叭出声：{author} {len(waited)} 句，中位 {statistics.median(waited) / 1000:.2f} 秒，"
              f"最慢 {max(waited) / 1000:.2f} 秒")
    print(f"录音和明细：{base.relative_to(ROOT)}.wav / .json / .log")


def main():
    from annie_runtime.__main__ import load_local_env

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--script", default="日常", choices=SCRIPTS)
    parser.add_argument("--label")
    parser.add_argument("--port", type=int, default=8790, help="主程序用这个端口，假 Room 用下一个")
    parser.add_argument("--env", action="append", default=[], metavar="名字=值", help="临时覆盖一个环境变量，可以写多次")
    args = parser.parse_args()
    args.label = args.label or args.script
    load_local_env(ROOT / ".env")
    if not os.environ.get("DASHSCOPE_API_KEY"):
        raise SystemExit("根目录 .env 里没有 DASHSCOPE_API_KEY")
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="annie-e2e-") as folder, open(OUT / f"{args.label}.log", "w") as log:
        report(args, *asyncio.run(converse(args, Path(folder), log)))


if __name__ == "__main__":
    main()
