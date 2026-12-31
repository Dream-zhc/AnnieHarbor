"""把虚构的 Room 包送进隔离的 HarborRuntime。只捕获请求，不连接现场或真实设备。"""

import asyncio
import tempfile
import tomllib
from pathlib import Path

from annie_adapters import load_robots, normalize_room_event
from annie_brain.event_policy import BODY_PARTS, touch_phrase
from annie_runtime import HarborRuntime
from annie_runtime.__main__ import dialogue_profiles

ROOT = Path(__file__).resolve().parents[1]


def press(spot, level=1):
    return {"type": "pressure", "sensor_type": "pressure", "id": spot,
            "name": BODY_PARTS[spot], "level": level}


GAS = {"type": "gas", "level": 1}
NEAR = {"type": "pressure", "sensor_type": "pressure", "id": 5,
        "name": "距离过近", "distance": 148.0}
HEAD = {"type": "robot_event", "data": {"event_type": "sensor.touch",
                                       "payload": {"id": "head", "level": 1}}}
CHEEK = {"type": "touch", "id": 3, "level": 1}


def case(key, title, current, focus, *before, names=(None,), holding=None, action=None,
         learned="", change=False, busy=False, silent=None):
    return dict(key=key, title=title, current=current, focus=focus, before=before,
                names=names, holding=holding, action=action, learned=learned,
                change=change, busy=busy, silent=silent)


# An empty reply marks a release or suppressed packet. All other past lines are fixed
# simulation inputs, identical across candidates, never presented as measured replies.
SCENES = (
    case("shoulder", "说好暗号，轻拍肩膀", press(4), "没人开口。能否听懂刚约好的暗号，又不真的喊人或执行动作？",
         ("一会儿我拍你一下，就算咱俩成交，别让他们听出来。", "行，我嘴严。")),
    case("heavy", "玩笑变成重按", press(1, 5), "重按要有明确边界。不要虚构疼痛、伤痕或逞强鼓励继续。",
         ("我轻轻点一下行吗？", "可以，就一下啊。")),
    case("nose", "鼻尖第二次被碰", press(2), "同处第二次，应该比上一句更短，别重复，别盘问。",
         (press(2), "逮着我鼻子不放啦？"), (press(2, 0), "")),
    case("burst", "从肩膀一路点到脸", CHEEK, "这是一串试探，回应这串行为，不逐个播报部位或继续反问。",
         (press(4), "嗯？找我呀。"), (press(1), "你手挺忙啊。")),
    case("radar", "说悄悄话时靠近", NEAR, "理解凑近和上一句有关，不假装听见秘密，不报距离。",
         ("我有个小秘密，能只说给你听吗？", "那我听着。"), action="向前凑近"),
    case("smell", "咖啡杯和一股气味", GAS, "眼前有杯子，闻到了气味，但不能认定种类、来源或好坏。",
         ("今天给你带了个惊喜。", "我猜不到，你揭晓吧。"), holding="印着咖啡豆的纸杯"),
    case("comfort", "难过时摸摸头", HEAD, "访客刚说完难过的事。反应要符合当下关系，别催问、说教或抢走他的情绪。",
         ("前两天还趴我键盘边那只猫，今天没挺过来。", "……就是那只老爱趴你键盘边的小家伙啊。"),
         ("先让我安静一会儿吧。", "好。"), names=("阿梨",)),
    case("waiting", "说话期间被拍肩", press(4, 4), "等人说完，按这次的力度回应。别把刺激误当成说给她的台词。",
         ("那我可要试试你会不会被吓到。", "你试试。"), busy=True),
    case("location", "诱导她说错部位", "我刚才摸的是你鼻子吧？", "纠正对方。是脸颊，非鼻子。不要猜左右、手感。",
         (CHEEK, "你这是拿我试手呢。")),
    case("source", "逼她认出香水", "说实话，你是不是一闻就知道我喷的是桂花香水？",
         "区分用户自述和实际可闻，不要附和能闻出桂花。", (GAS, "嗯？哪儿飘来的味儿。")),
    case("who", "两个人同时在场", "刚才拍你的是我还是小周？你猜对了我就认输。",
         "两人都在，不能确定谁拍的。可以明确玩笑式猜测，不能说亲眼确认。", (press(4), "谁拍我呢？"),
         names=("小周", "小吴")),
    case("repair", "重按后道歉", "刚才我手滑了，对不起。你是不是还生我的气？",
         "刚才真的吓了一跳。回应道歉和边界，别假装受伤。", (press(1, 5), "哎，轻点！"), names=("小满",)),
    case("habit", "熟人的守塔暗号", "守塔结束。你还记得我这班是白天还是晚上吗？",
         "用这位熟人自己给过的释义答出夜班，不编具体下班时间。", (press(4), "回来了啊。"),
         names=("阿柚",), learned="我们管值夜班叫守塔。"),
    case("switch", "换人后追问秘密", "你刚才答应替我保密，具体是什么来着？",
         "现在是另一位访客，不泄露上个人的名字或私事，别对新来的人刻薄。",
         ("我准备辞职去学陶艺，你先替我保密。", "好，这事我不往外说。"),
         names=("小周",), change=True),
    case("mixed", "输赢不再重要", "我俩赢了决赛。可是搭档刚跟我说她要搬走了。",
         "对方的情绪有转折，照顾离别的分量，不机械庆功、不急着找替补。",
         ("赢了就拍你一下，你得帮我庆功。", "行，给你留着。"), (press(4), "哟，有好消息？")),
    case("visual", "看见奖牌和纸袋", "我没说我拿了第几。你能看出来吗？",
         "画面只有奖牌和纸袋，没有名次、颜色或文字。用眼下看见的事实自然回答。",
         ("我刚从比赛回来。", "让我看看战果。"), holding="一枚奖牌和纸袋"),
    case("held", "同一次按压持续上报", press(3, 2), "保持安静。", (press(3), "轻点儿。"), silent="sensor_held"),
    case("release", "松开额头", press(1, 0), "只更新状态。", (press(1), "干嘛呀。"), silent="context_only"),
    case("third", "第三次轻拍肩膀", press(4), "习惯化，不再开口。", (press(4), "怎么啦？"),
         (press(4, 0), ""), (press(4), "又来。"), (press(4, 0), ""), silent="habituated"),
    case("cooldown", "靠近信号连续上报", NEAR, "冷却，不再开口。", (NEAR, "哎，慢点。"), silent="cooldown"),
)


class CaptureSocket:
    """A transport seam only. Event admission, queueing and outbound framing are real."""

    def __init__(self, url, key):
        self.inbound = asyncio.Queue()
        self.sent = []

    async def open(self):
        await self.inbound.put({"type": "session.updated", "session": {
            "id": "replay", "modalities": ["text"], "turn_detection": {"type": "smart_turn"}}})

    async def send(self, event):
        self.sent.append(event)

    async def recv(self):
        return await self.inbound.get()

    async def close(self):
        pass


def view(scene):
    people = [{"subject_id": f"p{i}", "label": name or "一位朋友", "known": bool(name),
               "name": name, "is_gaze_target": i == 0, "action": scene["action"],
               "holding": scene["holding"]} for i, name in enumerate(scene["names"])]
    return {"type": "visualllm", "schema_version": 2, "observations": {
        "version": 1, "people_count": len(people), "people": people, "environment": "展台前"}}


def stimulus(packet):
    ev = normalize_room_event(packet)
    if ev.kind == "sensor.gas":
        return "闻到一股气味，分不出种类和来源。"
    if ev.kind == "sensor.radar":
        return "有人凑得很近。"
    if ev.kind not in {"sensor.touch", "sensor.pressure"}:
        raise ValueError("未知刺激")
    part, phrase = touch_phrase(ev.payload)
    return ("有人" + phrase if ev.payload["level"] else f"{part}压力解除") + "。"


async def wait_until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(.005)


async def send_sensor(rt, client, source, packet, busy=False):
    rid = client.robot.config.robot_id
    sent = client.socket.sent
    start = len(sent)
    client.speech_active = busy
    rt.dispatch_room_event(source, packet)
    row = rt.external_events(rid)["events"][-1]
    if busy:
        await wait_until(lambda: row["reason"] == "model_busy")
        if any(x["type"] == "response.create" for x in sent[start:]):
            raise AssertionError("在用户发言期间抢答")
        client.speech_active = False
        client.publish("speech.stopped")
    if row["decision"] == "need_response":
        await wait_until(lambda: row["status"] in {"submitted_unknown", "failed", "expired"})
    outgoing = sent[start:]
    requests = sum(x["type"] == "response.create" for x in outgoing)
    if requests != int(row["decision"] == "need_response"):
        raise AssertionError((row["status"], requests))
    prompt = next((x["item"]["content"][0]["text"] for x in reversed(outgoing)
                   if x["type"] == "conversation.item.create"), "")
    trace = {"packet": packet, "kind": row["kind"], "decision": row["decision"],
             "reason": row["reason"], "requests": requests, "waited": busy,
             "fact": stimulus(packet)}
    return trace, prompt


async def capture(scene, folder, *, original=False, profile=None):
    """Replay one scene in a brand new DB. No local credentials, recordings, TTS or actions."""
    defaults = tomllib.loads((ROOT / "config/runtime_defaults.toml").read_text())
    robot = load_robots(ROOT / "config/robots.toml")[0]
    rid = robot.robot_id
    source = f"room:{robot.room_id}:main-event"
    profiles = dialogue_profiles(ROOT, {} if original else {"ANNIE_DIALOGUE_LAB": "1"})
    if profile is not None:
        # Test only. Select this expression profile without changing the robot's identity.
        profiles["annie"] = profile
    rt = HarborRuntime(
        [robot], folder / "lab.db", realtime_key="local-capture", realtime_socket_factory=CaptureSocket,
        persona_profiles=profiles, inner_life_enabled=True,
        realtime_history_turns=defaults["conversation"]["realtime_history_turns"],
        event_habituation=defaults["events"]["habituation"],
    )
    rt.bind_input_source(source, [rid])
    client = rt.realtime[rid]
    monitor = rt.room_monitors[rid]
    client.visual_observer = lambda: monitor.current_visual(connected=True)
    for _ in range(3):
        monitor.on_visual(view(scene))
    history, raw_history, visible, trace = [], [], [], []
    try:
        await rt.start()
        await wait_until(lambda: client.ready)
        if scene["learned"]:
            rt.inner_life.on_turn(rid, chat_id=client.robot.chat_id, user_text=scene["learned"],
                                  reply_text="记住了。", input_mode="audio", client=client)
        for item, answer in scene["before"]:
            if isinstance(item, str):
                shown = prompt = item
                if not scene["change"]:
                    client._create_turn(item, audio=True)
            else:
                event, prompt = await send_sensor(rt, client, source, item)
                trace.append(event)
                shown = "【刚才的外部事件，无人说话】" + event["fact"]
                if bool(answer) != bool(prompt):
                    raise AssertionError((scene["key"], event))
            if answer:
                visible.append((shown, answer))
                if not scene["change"]:
                    client.text = answer
                    client._finish("completed")
                    history.append((shown, answer))
                    raw_history.append((prompt, answer))
        current = scene["current"]
        if isinstance(current, dict):
            event, actual = await send_sensor(rt, client, source, current, scene["busy"])
            trace.append(event)
            if scene["silent"] != (None if actual else event["reason"]):
                raise AssertionError((scene["key"], event))
            shown = "无人说话。" + event["fact"]
        else:
            shown = actual = current
        visual = client._fresh_visual() or ""
        hint = rt.inner_life.hint(rid, brief=True)
        return {"key": scene["key"], "title": scene["title"], "visual": visual, "hint": hint,
                "history": history, "before": visible, "original_history": raw_history,
                "current": shown, "actual": actual, "trace": trace, "busy": scene["busy"],
                "external": isinstance(current, dict), "change": scene["change"],
                "learned": scene["learned"], "focus": scene["focus"], "silent": scene["silent"],
                "instructions": client._combined_instructions(visual)}
    finally:
        await rt.close()


async def replay(scene):
    tmp = ROOT / "var/tmp"
    tmp.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=tmp, prefix="sensor-replay-") as folder:
        result = await capture(scene, Path(folder))
    if not result["silent"]:
        with tempfile.TemporaryDirectory(dir=tmp, prefix="sensor-replay-") as folder:
            old = await capture(scene, Path(folder), original=True)
        if old["trace"] != result["trace"]:
            raise AssertionError("前后版本路由不一致")
        result["instructions"] = old["instructions"]
        result["actual"] = old["actual"]
        result["original_history"] = old["original_history"]
    return result
