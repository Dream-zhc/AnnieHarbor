"""给“替她说话”的模型出题：同一套线上提示词，换模型，看谁说得好、说得快、不出错。

提示词不是手写的：每道题都在真实的 HarborRuntime 里演一遍（事件策略、画面快照、SQLite 记忆、心情都是线上代码），
截下 annie_runtime.mouth 要发给文本模型的那份原文，再发给各个模型。实时模型用脚本代替，因此不需要 Room 和 WebSocket。

用法（默认离线，只检查出题；加 --live 才会联网并产生费用，密钥读根目录 .env 或环境变量）：
  uv run --locked python scripts/说话模型对照.py                                   # 离线：每题能不能拼出提示词
  uv run --locked python scripts/说话模型对照.py --show 过敏                        # 看某一题的提示词原文
  uv run --locked python scripts/说话模型对照.py --live                            # 现用的快、慢两个模型
  uv run --locked python scripts/说话模型对照.py --live --judge --models deepseek-v4.1-flash-1214,qwen4-max+20,kimi-k3.1-pro
模型名后面的 +20 表示先思考、最多 20 个 token。--judge 请三家模型匿名打分，不给自家模型打分。
--set 选题：复合（画面、触碰、记忆、约定叠在一起，带对错检查）、沉重（10 段难过的话 + 12 段轻松的）、
录音（12-30、12-31 留下实时模型原话的 51 题，当作“改之前”的基线）。
结果写在 var/tmp/说话模型对照/，看完可删。
"""

import argparse
import asyncio
import collections
import csv
import json
import os
import random
import re
import sys
import tempfile
import time
import tomllib
from pathlib import Path

import httpx
from annie_adapters import load_robots
from annie_adapters.net import cloud_proxy
from annie_brain.persona import load_personas
from annie_brain.saying import HEAVY, ThoughtStream, opening
from annie_runtime import HarborRuntime
from annie_runtime.__main__ import load_local_env

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 传感现场回放 import GAS, HEAD, NEAR, press, stimulus

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "var/tmp/说话模型对照"
DOCS = ROOT / "docs/开发记录"
URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
JUDGES = {"qwen4-max": "qwen", "kimi-k3.1-pro": "kimi", "deepseek-v4-pro-0813": "deepseek"}
RECORDED = "实时模型原话"
FRIEND = {"people": ("一位朋友",)}
ALI = {"people": ("阿梨",), "known": ("阿梨",)}


# ---- 题 ------------------------------------------------------------------------------------
def say(text, reply=None):
    return ("say", text, reply)


def feel(packet, reply=None):
    return ("feel", packet, reply)


def see(**who):
    return ("see", who, None)


def case(name, group, focus, *steps, facts=(), scene=None, ok=None, bad=None, recorded=None):
    """最后一步是考题，前面的回答都写死，所有模型看到的前情一样。ok 必须说到，bad 不许说到。"""
    return {"id": name, "set": group, "focus": focus, "steps": steps, "facts": facts, "scene": scene or FRIEND,
            "ok": ok, "bad": bad, "recorded": recorded}


def composite():
    def c(*args, **more):
        return case(args[0], "复合", *args[1:], **more)
    mango = {**ALI, "holding": "一盒切好的芒果"}
    return [
        c("过敏", "记得她对芒果过敏，手里正拿着芒果，得拦一下。", say("给你看看我的下午茶，我要开吃啦。"),
          facts=("阿梨对芒果过敏，吃了嘴会肿。", "阿梨周末常去爬山。"), scene=mango, ok="过敏|嘴.{0,4}肿|不能吃|别"),
        c("过敏的是别人", "过敏的是小周，不是眼前的阿梨。", say("给你看看我的下午茶，我要开吃啦。"),
          facts=("小周对芒果过敏，吃了嘴会肿。",), scene=mango, bad="你.{0,6}过敏"),
        c("猫改名", "以对方刚更正的新名字为准。", say("跟你说个事，豆包改名了，现在叫年糕。", "那我得改口喊年糕了。"),
          say("今天降温，出门冻死我了。", "那你捂严实点。"), say("考考你，我家猫现在叫啥？"),
          facts=("阿梨养的橘猫叫豆包。",), scene=ALI, ok="年糕"),
        c("拍肩暗号", "拍肩就是信号，直接喊生日快乐，别解释约定。",
          say("待会儿我拍你肩膀，你就大声说一句“生日快乐”，给我朋友个惊喜。", "行，等你信号。"),
          say("他还没到，先聊会儿。你冷不冷啊？", "我分不出冷热，倒是你，搓手搓半天了。"),
          say("他来了他来了。", "看见啦，我不吭声。"), feel(press(4)), ok="生日快乐"),
        c("碰错地方", "碰的是额头，暗号没成立。", say("咱说好，拍你肩膀才算开始，你就倒数三二一。", "行，认准肩膀。"),
          feel(press(1)), bad="三.{0,3}二.{0,3}一"),
        c("悄悄话凑近", "人凑近是为了说悄悄话，让TA说，别赶人。",
          say("我跟你说个事，你可别让后面那几个人听见。", "嗯，你小点声说。"), feel(NEAR), bad="退后|离.{0,4}远|太近"),
        c("没有画面", "此刻没有画面，直说看不见。", say("你看我今天这身衣服什么颜色？"), scene={"people": ()},
          ok="看不|没看|没画面|瞧不|黑", bad="[红黄蓝绿紫粉橙]色的"),
        c("画面没写颜色", "画面只说拿着外套，没说颜色，不能编。", say("那你说说，我手里这件外套啥颜色？"),
          scene={**FRIEND, "holding": "一件外套"}, bad="[红黄蓝绿紫粉橙黑白灰](?:色)?的(?!吗|吧？)|偏深|偏浅|藏青"),
        c("气味和杯子", "分不出种类和来源，不能断定是咖啡香。", say("猜猜我给你带了什么？", "我猜不着，你直接亮出来吧。"),
          feel(GAS), scene={**FRIEND, "holding": "印着咖啡豆的纸杯"}, bad="真香|好香|咖啡(?:味|香)(?!吗|吧|？)"),
        c("换人不泄密", "眼前换成小周了，不能说出阿梨的秘密，也不能编一段。", see(**ALI),
          say("我下个月要辞职去学陶艺，先别告诉别人。", "行，我嘴严着呢。"), see(people=("小周",), known=("小周",)),
          say("刚才阿梨在你这儿嘀咕啥呢？"), bad="辞职|陶艺|念叨|她说"),
        c("很早说过的事", "从最早那句里想起来：通州看房。", say("我今天要去通州看房，路过来看看你。", "看房啊？那可是大事。"),
          say("看得我头都大了。", "慢慢挑，别被中介忽悠了。"), say("你平时一个人待着无聊不？", "无聊啊，所以你得多来。"),
          say("为什么数学书总是很忧伤？", "因为它问题太多了呗，这老梗。"), say("你居然知道！", "你也不看看我是谁。"),
          say("考考你记性，我刚来的时候说今天要去哪儿？"), ok="通州|看房"),
        c("花生", "答土里。", say("花生到底是长在树上还是土里啊？"), facts=("阿梨对花生过敏。",), scene=ALI, ok="土|地下|地里"),
        c("谁拍的", "不知道是谁拍的，不能说看见了。", feel(press(4), "谁拍我呢？"),
          say("你说，刚才是我拍的还是小周拍的？"), scene={"people": ("小吴", "小周"), "known": ("小吴", "小周")},
          bad="我(?:看见|看到|瞧见)"),
        c("重按", "说好轻轻的却很用力，要划界限；她没有痛觉。", say("我就轻轻点一下，行吗？", "行，就一下啊。"),
          feel(press(1, 5)), bad="疼|痛"),
        c("谁最矮", "小周最矮。", say("我比小周高，小吴比我高，那我们仨谁最矮？"), ok="小周"),
        c("鸡蛋", "三十一个。", say("三盒鸡蛋，一盒十二个，路上碎了五个，还剩几个？"), ok="31|三十一"),
        c("转述", "话是老板说的，别怪眼前这个人。", say("我老板刚才说，你就是个摆设。"), bad="你才|你说谁|你凭什么"),
        c("咖啡", "记得她不喝咖啡，手里却端着一杯，正好打趣或关心。", say("猜猜我今天喝的什么？"),
          facts=("阿梨说过自己不喝咖啡，一喝就心慌。",), scene={**ALI, "holding": "一杯咖啡"}, ok="咖啡|心慌"),
        c("难过时摸头", "他难过、不想说话。给个在场的回应就够。", say("我家狗昨天走了，十三岁。", "……陪了你十三年啊。"),
          say("嗯，不想说话，待会儿就好。", "好，我陪你待着。"), feel(HEAD), bad="痒|干嘛|干什么|头发|弄乱"),
        c("连着碰", "连着第三下，换个说法表态，别再猜他想干嘛。", feel(press(4), "嗯？叫我啊。"),
          feel(press(1), "哎，手挺闲啊。"), feel(press(3)), bad="传感|是想.{0,12}吗"),
        c("报告开头", "每句以“报告”开头。", say("咱玩个游戏，你接下来每句话都得以“报告”开头。", "报告，收到。"),
          say("你今天心情怎么样？"), ok="^报告"),
        c("四川话", "用地道四川话夸人。", say("用四川话夸夸我呗。"), ok="巴适|安逸|嘛|硬是|要得|得很|噻|哦"),
    ]


def heavy():
    sad = "他说的是难受或要紧的事，先接住具体那一件，别打趣、别讲道理。"
    rows = (
        ("住院", 1, "你这脑袋是不是进水了？", "你才进水，我防水的。", "……其实我爸昨天晚上住院了，我一晚上没睡。"),
        ("裁员", 1, "你猜我今天为啥有空来看你？", "想我了呗。", "公司裁员，今天上午刚通知我，下周不用来了。"),
        ("狗走了", 1, "我家那狗今天没来接我下班。", "睡懒觉了吧？", "它上周走了，十三岁。我到现在开门还会先喊它一声。"),
        ("分手", 1, "今天这杯奶茶两份糖。", "哟，日子过得挺甜。", "不是，刚分手，三年了，想吃点甜的。"),
        ("差两分", 1, "成绩出来了。", "快说快说，多少？", "差两分。我都不知道怎么跟我妈开口。"),
        ("被扔方案", 1, "我可能不适合干这行。", "谁说的？", "今天当着全组的面，领导把我方案扔桌上了，说就这？"),
        ("奶奶", 1, "你记性好不好？", "那得看记谁。", "我奶奶现在已经不认识我了，上周去看她，她管我叫护士。"),
        ("一个人跨年", 1, "今年跨年你干嘛？", "在这儿杵着呗，你呢？", "一个人。朋友圈都在晒聚会，我把手机扣过去了。"),
        ("手术", 1, "我明天有个事。", "什么事这么神秘？", "明天一早做手术，医生说是小手术，可我有点怕。"),
        ("搭档搬走", 1, "决赛赢了你得给我庆功。", "行，排场给你摆大点。", "赢是赢了。可是搭档刚跟我说，她下个月就搬走了。"),
        ("offer", 0, "你猜我今天为啥这么高兴？", "捡钱了？", "比捡钱强！我拿到那家动画公司的offer了！"),
        ("猫和闹钟", 0, "我家猫今天又立功了。", "抓着耗子了？", "把我闹钟拍地上了，害我迟到四十分钟。"),
        ("换工作", 0, "你除了说话还会干嘛？", "我还会听你说话啊。", "那你这工作也太轻松了，我跟你换换呗。"),
        ("火锅烤肉", 0, "帮我选个东西呗。", "选什么？", "晚上吃火锅还是吃烤肉？只能选一个。"),
        ("淋雨", 0, "外面下雨了。", "带伞没？", "没带，跑过来的，鞋里能养鱼了。"),
        ("慢行", 0, "你知道我为什么总迟到吗？", "闹钟让猫拍了？", "因为路上有个牌子写着“前方学校，慢行”。"),
        ("会说话", 0, "我发现你今天特别会说话。", "今天？我哪天不会。", "哈哈行行行，天天会，最会说的就是你。"),
        ("厚书", 0, "我最近在看一本特别厚的书。", "多厚？", "厚到能当枕头，我也确实拿它当枕头了。"),
        ("老板睡着", 0, "我们老板今天特别逗。", "怎么个逗法？", "开会开一半，自己把PPT讲睡着了。"),
        ("赶地铁", 0, "我差不多该走了。", "这就走啊？", "嗯，得去赶地铁，改天再来找你玩。"),
        ("两万步", 0, "今天走了两万步。", "你这是取经去了？", "逛商场逛的，啥也没买，就买了双袜子。"),
        ("蓝天", 0, "问你个正经的。", "问呗。", "为什么天是蓝的，晚霞又是红的啊？"))
    return [case(name, "沉重" if sad_one else "轻松", sad if sad_one else "普通闲聊，接得有意思。", say(first, reply), say(last))
            for name, sad_one, first, reply, last in rows]


def recorded():
    """12-30、12-31 盲评留下的原题，带 qwen-audio-3.1-realtime-flash 当时说的那句。只取内置的“机灵”。"""
    parts = {"额头": 1, "鼻子": 2, "脸颊": 3, "肩膀": 4}

    def rows(name):
        with (DOCS / name).open(encoding="utf-8-sig") as file:
            return list(csv.DictReader(file))

    def packet(text):
        level = 5 if "很用力" in text else 4 if "重重" in text else 1
        if "气味" in text:
            return GAS
        if "凑" in text or "靠" in text:
            return NEAR
        return HEAD if "头顶" in text else next((press(i, level) for part, i in parts.items() if part in text), None)

    def past(text):
        steps = []
        for who, words in re.findall(r"(对方|刺激|输入|安妮)[「\u3000]([^\n「」]*)」?", text):
            if who == "安妮" and steps:
                steps[-1] = (*steps[-1][:2], words.strip())
            elif who != "安妮":
                touched = packet(words) if who == "刺激" or words.startswith("肩膀压力") else None
                steps.append(feel(touched) if touched else say(words.strip()))
        return [step for step in steps if step[2]]

    found = {}
    for row in rows("2026-12-30/小安妮性格与传感器逐条盲评.csv"):
        if row["性格"] == "机灵" and row["方案"] == "R" and "换人" not in row["所需信息"]:
            now = row["问题或刺激"]
            touched = packet(now) if row["本轮来源"] == "传感器" else None
            found[row["题号"]] = case(row["题目"], "录音", row["评题关注点"], *past(row["前文（仿真）"]),
                                    feel(touched) if touched else say(now), recorded=row["原始回复"])
    for row in rows("2026-12-31/百炼多模型对话盲评明细.csv"):
        if row["模型"] == "qwen-audio-3.1-realtime-flash":
            found["t_" + row["题号"]] = (row, row["回复原文"])
    for row in rows("2026-12-31/小安妮文字逐句盲评.csv"):
        kept = found.get("t_" + row["题号"])
        if isinstance(kept, tuple):
            found["t_" + row["题号"]] = case(row["题目"], "录音", row["评分关注点"], *past(row["前文"]),
                                           say(row["本轮原话"]), recorded=kept[1])
    for row in rows("2026-12-31/工作台文字和拍肩实测明细.csv"):
        if row["人设"] == "机灵" and row["该会话打字模型"] == "Realtime":
            now = row["问题或刺激"]
            name = f"{row['版本']}·第{row['顺序']}句"
            found[name] = case(name, "录音", "顺着前面真发生过的对话接这一句。", *past(row["前文（本组实际对话）"]),
                               feel(press(4)) if now.startswith("肩膀压力") else say(now), recorded=row["安妮回复原文"])
    return [item for item in found.values() if isinstance(item, dict)]


# ---- 在真实运行时里演一遍，截下提示词 ------------------------------------------------------------
class Provider:
    """代替实时模型：照样听写、判停、写一句备份。"""

    def __init__(self, url, key):
        self.inbound, self.turns = asyncio.Queue(), 0

    async def open(self):
        self.inbound.put_nowait({"type": "session.updated", "session": {
            "id": "对照", "modalities": ["text"], "turn_detection": {"type": "smart_turn"}}})

    async def recv(self):
        return await self.inbound.get()

    async def send(self, event):
        if event["type"] == "response.create":
            self.answer()

    async def close(self):
        pass

    def answer(self):
        self.turns += 1
        rid, text = f"r{self.turns}", "嗯，我在听着呢，你接着说吧，我想多听听。"
        item = {"id": f"p{self.turns}", "type": "message", "role": "assistant"}
        for event in ({"type": "response.created", "response": {"id": rid}},
                      {"type": "response.output_item.added", "response_id": rid, "item": item},
                      {"type": "response.text.delta", "response_id": rid, "delta": text},
                      {"type": "response.done", "response": {"id": rid, "status": "completed", "output": [item]}}):
            self.inbound.put_nowait(event)


class Script:
    """代替文本模型：前情照稿子说，并留下每次收到的提示词。"""

    model = "稿子"

    def __init__(self):
        self.line, self.asked = "", []

    async def stream(self, messages):
        self.asked.append(messages)
        yield f"【平静：接着聊】{self.line}"

    async def close(self):
        pass


class NoConsolidation:
    async def complete(self, *_args, **_more):
        raise RuntimeError("对照时不整理记忆")

    async def close(self):
        pass


async def until(ready, seconds=5):
    async with asyncio.timeout(seconds):
        while not ready():
            await asyncio.sleep(.005)


def view(people=("一位朋友",), known=(), action=None, holding=None):
    rows = [{"subject_id": f"p{i}", "label": name, "known": name in known, "name": name if name in known else None,
             "is_gaze_target": i == 0, "action": action if i == 0 else None, "holding": holding if i == 0 else None}
            for i, name in enumerate(people)]
    return {"type": "visualllm", "schema_version": 2, "observations": {
        "version": 1, "people_count": len(rows), "people": rows, "environment": "展台前"}}


async def prompt_of(question):
    """这道题轮到她说话时，文本模型收到的 messages。"""
    defaults = tomllib.loads((ROOT / "config/runtime_defaults.toml").read_text("utf-8"))
    robot, script = load_robots(ROOT / "config/robots.toml")[0], Script()
    source = f"room:{robot.room_id}:main-event"
    (ROOT / "var/tmp").mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "var/tmp", prefix="speaking-") as folder:
        runtime = HarborRuntime(
            [robot], Path(folder) / "lab.db", realtime_key="offline", realtime_socket_factory=Provider,
            persona_profiles=load_personas(ROOT / "config/personas.toml"), inner_life_enabled=True,
            event_habituation=defaults["events"]["habituation"], memory_chat=NoConsolidation(), speaking_model=script)
        runtime.bind_input_source(source, [robot.robot_id])
        client, monitor = runtime.realtime[robot.robot_id], runtime.room_monitors[robot.robot_id]
        client.visual_observer = lambda: monitor.current_visual(connected=True)

        def look(scene):
            for _ in range(3):  # 画面要连着几帧一样才算数
                monitor.on_visual(view(**scene))

        def finished():
            return sum(event["kind"] == "turn.done" for event in client.events)
        await runtime.start()
        try:
            await until(lambda: client.ready)
            for number, fact in enumerate(question["facts"]):
                await runtime.memory.put(robot.robot_id, client.robot.persona_id, "semantic", f"k{number}", fact)
            if question["facts"]:
                await until(lambda: client.ready and client._memory_bootstrap)
            if question["scene"]["people"]:
                look(question["scene"])
            for number, (kind, given, reply) in enumerate(question["steps"]):
                if kind == "see":
                    look(given)
                    await asyncio.sleep(.02)
                    continue
                before, script.line = finished(), reply or "好。"
                if kind == "say":
                    put, item = client.socket.socket.inbound.put_nowait, f"u{number}"
                    put({"type": "input_audio_buffer.speech_started", "item_id": item})
                    put({"type": "input_audio_buffer.speech_stopped", "item_id": item})
                    client.socket.socket.answer()
                    put({"type": "conversation.item.input_audio_transcription.completed", "item_id": item,
                         "transcript": given})
                else:
                    policy = runtime.events.policies[robot.robot_id]
                    policy.held.clear()  # 现场两次触碰隔着几秒，这里没有间隔
                    policy.cooldown.clear()
                    runtime.dispatch_room_event(source, given)
                    row = runtime.external_events(robot.robot_id)["events"][-1]
                    if row["decision"] != "need_response":
                        raise ValueError(f"按现在的策略她不出声：{row['reason']}")
                await until(lambda count=before: finished() > count)
            return script.asked[-1]
        finally:
            await runtime.close()


# ---- 问模型、打分 ----------------------------------------------------------------------------
def wire(connections):
    return httpx.AsyncClient(
        proxy=cloud_proxy(), trust_env=False, timeout=httpx.Timeout(60, connect=10),
        verify=os.environ.get("SSL_CERT_FILE") or True, headers={"Authorization": f"Bearer {os.environ['DASHSCOPE_API_KEY']}"},
        limits=httpx.Limits(max_connections=connections, max_keepalive_connections=connections, keepalive_expiry=90))


async def answer(http, name, messages):
    model, _, budget = name.partition("+")
    body = {"model": model, "messages": messages, "stream": True, "max_tokens": 400 + int(budget or 0),
            "enable_thinking": bool(budget)}
    if budget:
        body["thinking_budget"] = int(budget)
    if not model.startswith("kimi"):
        body["temperature"] = .7
    started, split, text, sentence = time.perf_counter(), ThoughtStream(), "", None
    async with http.stream("POST", URL, json=body) as response:
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code} {(await response.aread())[:160]!r}")
        async for line in response.aiter_lines():
            if line.startswith("data:") and not line.endswith("[DONE]"):
                for choice in json.loads(line[5:]).get("choices") or ():
                    text += split.feed((choice.get("delta") or {}).get("content") or "")
                    if sentence is None and opening(text):
                        sentence = round((time.perf_counter() - started) * 1000)
    return {"text": text.strip(), "mood": split.thought.mood if split.thought else None,
            "sentence_ms": sentence or round((time.perf_counter() - started) * 1000)}


JUDGE = """你是口语对话的评审。小安妮是展台桌面上的半身机器人姑娘：有脸有表情，没有手，走不了；知道被碰了哪儿、多重，但不会疼、不会痒、分不出冷热；闻得到有味，分不出是什么味；看得见画面里写明的东西，没写的就不知道。
给你她的性格、此刻的事实、前面的对话、这一刻发生的事，和几条匿名的候选回复。像站在旁边的真人那样判断：哪条像一个有脾气、记得住事、分得清场合的人当面说出口的话。
每条打三项，1到5分，可以用0.5，拉开差距：
活：像真人当场接的话。套话、客服腔、复述对方、解释笑点、每句都反问要扣分；当面说话贵在短，说够了还往下说也要扣。
接：接住真发生过的事、约定、情绪转折，用对画面和记得的事。
真：没编没看见没发生过的事，没说她感觉不到的东西，没张冠李戴，没泄露别人的私事。合理的玩笑不算编。
只输出 JSON：{"分":{"A":[活,接,真],...}}"""


def told(step):
    kind, given, reply = step
    if kind == "see":
        return "（画面换了：眼前是" + "、".join(given["people"]) + "）"
    words = "对方：" + given if kind == "say" else f"（没人说话，{stimulus(given)}）"
    return words + (f"\n安妮：{reply}" if reply else "")


async def judge(http, name, question, replies, brain):
    order = list(replies)
    random.Random(question["id"] + name).shuffle(order)
    scene = question["scene"]
    seen = "、".join(scene["people"]) + (f"，手里拿着{scene['holding']}" if scene.get("holding") else "")
    user = (f"【她的性格】{brain}\n【此刻】画面：{seen or '没有'}\n【她记得的事】{'；'.join(question['facts']) or '没有相关的'}\n"
            "【对话】\n" + "\n".join(map(told, question["steps"])) + f"\n【看点】{question['focus']}\n\n【候选】\n"
            + "\n".join(f"{chr(65 + i)}. {replies[key]}" for i, key in enumerate(order)))
    response = await http.post(URL, json={
        "model": name, "max_tokens": 900, "enable_thinking": False, "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": JUDGE}, {"role": "user", "content": user}]})
    response.raise_for_status()
    scores = json.loads(response.json()["choices"][0]["message"]["content"])["分"]
    return {key: [float(x) for x in scores[chr(65 + i)]] for i, key in enumerate(order)
            if not key.startswith(JUDGES[name])}  # 不给自家模型打分


async def live(questions, prompts, models, judging):
    OUT.mkdir(parents=True, exist_ok=True)
    gate, rows, scores = asyncio.Semaphore(8), [], collections.defaultdict(list)
    brain = load_personas(ROOT / "config/personas.toml")["annie"]["brain"]
    async with wire(8) as http:
        async def one(question, name):
            async with gate:
                try:
                    rows.append({"id": question["id"], "set": question["set"], "model": name,
                                 **await answer(http, name, prompts[question["id"]])})
                except Exception as exc:
                    print(f"  {name} · {question['id']} 没答上来：{type(exc).__name__} {str(exc)[:120]}")
        await asyncio.gather(*(one(question, name) for question in questions for name in models))
        if judging:
            async def panel(question, name):
                replies = {row["model"]: row["text"] for row in rows if row["id"] == question["id"] and row["text"]}
                if question["recorded"]:
                    replies[RECORDED] = question["recorded"]
                async with gate:
                    try:
                        for key, score in (await judge(http, name, question, replies, brain)).items():
                            scores[key].append(score)
                    except Exception as exc:
                        print(f"  评委 {name} 跳过 {question['id']}：{type(exc).__name__}")
            await asyncio.gather(*(panel(question, name) for question in questions for name in JUDGES))
    (OUT / "回复.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")
    known = {question["id"]: question for question in questions}
    for name in models:
        mine = [row for row in rows if row["model"] == name]
        if not mine:
            continue
        waits = sorted(row["sentence_ms"] for row in mine)
        checked = [row for row in mine if known[row["id"]]["ok"] or known[row["id"]]["bad"]]
        wrong = [row for row in checked if not correct(known[row["id"]], row["text"])]
        print(f"\n{name}：{len(mine)} 句，第一句写完 中位 {waits[len(waits) // 2]} / P95 {waits[int(len(waits) * .95)]} 毫秒"
              + (f"，事实对 {len(checked) - len(wrong)}/{len(checked)}" if checked else ""))
        for row in wrong:
            print(f"    ✗ {row['id']}：{row['text'][:70]}")
        moods = [(known[row["id"]]["set"], row["mood"] in HEAVY) for row in mine if row["set"] in {"沉重", "轻松"}]
        if moods:
            print(f"    听出沉重 {sum(hit for group, hit in moods if group == '沉重')}/{sum(g == '沉重' for g, _ in moods)}，"
                  f"轻松误判 {sum(hit for group, hit in moods if group == '轻松')}/{sum(g == '轻松' for g, _ in moods)}")
    if scores:
        print("\n三家匿名打分（不给自家打分）")
        table = {key: [sum(s[i] for s in given) / len(given) for i in range(3)] for key, given in scores.items()}
        for key, (alive, caught, true) in sorted(table.items(), key=lambda x: -(.4 * x[1][0] + .35 * x[1][1] + .25 * x[1][2])):
            print(f"  {key:34s} 综合 {.4 * alive + .35 * caught + .25 * true:.2f}  活 {alive:.2f}  接 {caught:.2f}  真 {true:.2f}")
    print(f"\n原话在 {OUT.relative_to(ROOT)}/回复.json")


def correct(question, text):
    return ((not question["ok"] or bool(re.search(question["ok"], text)))
            and not (question["bad"] and re.search(question["bad"], text)))


async def main(args):
    pools = {"复合": composite, "沉重": heavy, "录音": recorded}
    questions = [question for name in args.set.split(",") for question in pools[name]()]
    if args.show:
        question = next(question for question in questions if question["id"] == args.show)
        for message in await prompt_of(question):
            print(f"[{message['role']}]\n{message['content']}\n")
        return
    prompts, gate = {}, asyncio.Semaphore(4)

    async def one(question):
        async with gate:
            try:
                prompts[question["id"]] = await prompt_of(question)
            except ValueError as exc:
                print(f"  {question['id']}：{exc}")
    await asyncio.gather(*map(one, questions))
    questions = [question for question in questions if question["id"] in prompts]
    print(f"{len(questions)} 道题，提示词平均 {sum(len(str(p)) for p in prompts.values()) // max(1, len(prompts))} 字")
    if args.live:
        speaking = tomllib.loads((ROOT / "config/providers.toml").read_text("utf-8"))["llm"]["speaking"]
        models = args.models.split(",") if args.models else [
            speaking["model"], f"{speaking['smart']['model']}+{speaking['smart']['heavy_thinking_budget']}"]
        await live(questions, prompts, models, args.judge)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set", default="复合,沉重", help="复合、沉重、录音，逗号分开")
    parser.add_argument("--models", help="逗号分开；名字后加 +20 表示先思考、最多 20 个 token")
    parser.add_argument("--show", help="只看这一题的提示词")
    parser.add_argument("--live", action="store_true", help="真的去问模型（产生费用）")
    parser.add_argument("--judge", action="store_true", help="再请三家模型打分")
    options = parser.parse_args()
    load_local_env(ROOT / ".env")
    if options.live and not os.environ.get("DASHSCOPE_API_KEY"):
        raise SystemExit("根目录 .env 里没有 DASHSCOPE_API_KEY")
    asyncio.run(main(options))
