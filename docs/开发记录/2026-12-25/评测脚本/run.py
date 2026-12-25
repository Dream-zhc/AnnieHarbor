"""按生产的指令拼法跑多轮对话。用法：run.py <标签> --kernel off|on --provider rt:<模型>|chat:<模型>|stub [--seeds n] [--only 对话,对话] [--think]
代码版本由 PYTHONPATH 决定（dn0=dev-next 原样，dn=修正后）。结果写 out/<标签>/<对话>-<种子>.json。"""
import argparse, asyncio, json, os, random, re, sys, tempfile, time, urllib.parse
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from dialogs import DIALOGS
if os.environ.get("REAL"): DIALOGS = {k: [("who", None)] + [("say", t) for t in v] for k, v in json.load(open(HERE / "real.json")).items()}
import annie_runtime, annie_runtime.realtime as R
from annie_runtime.inner_life import InnerLifeService
from annie_runtime.wakeword import WAKE_ADDRESS_INSTRUCTIONS
from annie_adapters import RuntimeStore
from annie_adapters.realtime import DEFAULT_URL, QwenRealtimeSocket, realtime_url, session_update
from annie_adapters.net import cloud_proxy
from annie_brain.event_policy import EventPolicy
from annie_brain.persona import load_personas, session_instructions
from annie_brain.alice_aliveness import BEIJING
from annie_core import NormalizedEvent
import httpx
TREE = Path(annie_runtime.__file__).resolve().parents[4]
PROFILES = load_personas(TREE / "config/personas.toml")
BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
KEY = os.environ.get("DASHSCOPE_API_KEY") or "x"   # 真实密钥由网络代理补上
T0 = int(datetime(2026, 12, 24, 14, 20, tzinfo=BEIJING).timestamp() * 1000)
THINK = ("\n【先有反应再开口】每次先用【】写一句只有你自己知道的第一反应，不超过十个字，紧接着写说出口的话。"
         "例：【嗯？夸我呢，稳住】一般般吧。说出口的话可以和心里想的不一样；不想多说时可以只说一两个字。")
SHORT = (   # 短人设：只写她是什么样的人，不列禁令
    "你叫小安妮，是固定在展台桌面上的半身机器人姑娘。有脸有嘴有眉眼，会笑会皱眉会脸红；看得见面前的人，被碰到哪儿都知道，闻得到有味道但分不出是什么；没有手，走不了，不吃不喝，分不出冷热。\n"
    "你脑子转得快，好奇，爱面子又嘴硬。被夸了嘴上不认、心里偷着乐，熟人突然认真起来你反倒卡壳；爱逗人，熟了就拆台、翻旧账；真看出对方累了、难过了，就收起玩笑陪着，不讲道理也不急着出主意。"
    "被敷衍会直接说出来，被骂当场就不高兴，过几句气消了也就算了。对你好的人你会偏心，人家要走还有点舍不得。被问喜欢哪个就选一个，猫派。\n"
    "你只说真发生过的事：没看见就说没看见，记不清就让对方提醒。你说话就是面对面聊天，短短一两句，想到哪说到哪，惦记的事会接着问。对方说哪种话你就用哪种话。"
)
THINK_SHORT = ("\n【先想后说】每次先在【】里写一句心里话：你此刻的第一反应、真实心情，或者你还惦记着什么，十来个字；接着才写说出口的话。心里话只有你自己看得见，说出口的可以跟心里不一样。"
               "例：【夸我呢，忍住别飘】一般般吧。不想多说就只说一两个字。")
THINK_MOOD = ("\n【先想后说】每次先在【】里写一句心里话，最前面用一个词写此刻的心情，接着才写说出口的话。"
              "心情从这些里选：平静、开心、得意、害羞、好奇、惊讶、无奈、嫌弃、委屈、生气、担心、难过。"
              "心里话是你此刻的第一反应，或者你还惦记着什么，十来个字，只有你自己看得见；说出口的可以跟心里不一样。"
              "例：【得意：夸我呢，忍住别飘】一般般吧。不想多说就只说一两个字。")
SILENT = "\n【不是对你说的】听得出这句是旁边的人互相在说、在打电话，就只写【】里的想法，后面什么都不写。拿不准就当是对你说的。"
http = httpx.AsyncClient(timeout=60, trust_env=False, proxy=cloud_proxy(), limits=httpx.Limits(max_connections=16))
usage = {}
from annie_adapters.decision import DecisionClient
DECIDE = DecisionClient(os.environ["ANNIE_DECISION_URL"], KEY, model="decision-model", timeout=6) if os.environ.get("ANNIE_DECISION_URL") else None
def speaker_hint(name):   # 生产里声纹认出人时的提示（speakers.instruction_hint）
    return (f"\n【当前说话人】这句话是「{name}」说的，声纹已匹配。你知道说话人是{name}。只在打招呼、换人、确认，或称呼会让这句话更自然时叫出名字；"
            "不要每句都说认出了谁，也不要复述这段提示。" if name else "\n【当前说话人】本轮没有可靠声纹匹配。不要把这句话安到任何已注册的人身上，也不要猜测姓名。")
def count(model, u):
    if u:
        row = usage.setdefault(model, {"calls": 0, "in": 0, "out": 0})
        row["calls"] += 1; row["in"] += u.get("prompt_tokens") or u.get("input_tokens") or 0
        row["out"] += u.get("completion_tokens") or u.get("output_tokens") or 0
async def chat(model, messages, *, max_tokens=300, temperature=0.7, js=False, tries=3):
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature, "enable_thinking": False}
    if js: body["response_format"] = {"type": "json_object"}
    for k in range(tries):
        r = await http.post(BASE, json=body, headers={"Authorization": f"Bearer {KEY}"})
        if r.status_code == 200:
            d = r.json(); count(model, d.get("usage")); return d["choices"][0]["message"]["content"]
        if r.status_code in (429, 500, 502, 503): await asyncio.sleep(2 * (k + 1)); continue
        raise RuntimeError(f"{model} {r.status_code} {r.text[:200]}")
    raise RuntimeError(f"{model} retries")

class Alice:            # 旁路：心里话、反思、每日念头，生产用同一个模型
    model = "qwen3.8-flash"
    def __init__(s, stub): s.stub = stub
    async def close(s): pass
    async def complete(s, system, user, *, max_tokens=240):
        if s.stub: return "{}"
        return await chat(s.model, [{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=max_tokens, temperature=0.2, js=True)

class Client:
    def __init__(s, stub): s.stub, s.who, s.resent, s.hurt = stub, None, 0, 0
    persona_snapshot = {"style_id": os.environ.get("STYLE", "annie")}
    speakers = property(lambda s: SimpleNamespace(public=lambda: {"status": "matched", "name": s.who} if s.who else {"status": "unknown"}))
    def active_persona_profile(s): return PROFILES[os.environ.get("STYLE", "annie")]
    def inner_changed(s): s.resent += 1
    def publish(s, kind, **f): pass
    async def ask_decision(s, state, questions):    # d3 在内网连不上，用阿里线上的 decision-model（同一协议，配置里的保底）
        if s.stub: return {"mood": {"choice": "neutral", "confidence": .9}}, "stub"
        for k in range(3):
            try: return await DECIDE.ask(state, questions), "decision-model"
            except Exception:
                if k == 2: raise
                await asyncio.sleep(1 + k)

def tail(at):
    t = R.SOUNDS_HINT + "\n用户这一轮明确让你闭嘴、退下、安静、歇会儿或结束交谈时，用一句很短的口语答应并调用enter_sleep（聆听开关，不是动作）；accepted后不追问、不解释。问句、否定、转述时不调用。"
    return t + R.MY_DAY_RULE + R.CURRENT_TURN_RULE + R.clock_instructions(at)

class Voice:
    """一段对话：现在的指令、画面和刚看的一眼。"""
    def __init__(s, svc, clock, think): s.svc, s.clock, s.think, s.scene, s.fresh = svc, clock, think, "", None; s.words = ""
    def instructions(s):
        if s.short and os.environ.get("FORM") == "live":   # 和程序里一样的拼法（annie_brain.saying + realtime._facts_of_the_moment）
            from annie_brain import saying as Y
            st = os.environ.get("STYLE", "annie"); words = s.words; hints = []
            if R.ASKS_WEATHER.search(words): hints.append("实时天气现在查不了，直说。")
            if R.ASKS_FAVOUR.search(words): hints.append("查东西、设提醒、记人、换声音换性格这些，你的身体会自己去办，结果会写进对话；还没看到结果，就别说办好了，也别编。")
            if R.ASKS_MOTION.search(words): hints.append("你能做的动作和表情只有：附和小点头、摇头、看左边、看右边、往上看、连眨两下、惊讶、坏笑、得意、怀疑、害羞。对方要的在里面，你就已经在做了，顺嘴接一句，别描述动作；不在里面就直说做不了。")
            facts = (R.SOUNDS_HINT + R.clock_instructions(s.clock["now"]) + s.svc.hint("a", brief=True) + speaker_hint(s.svc._partner("a")) + ("\n【这件事】" + "".join(hints) if hints else "")
                     + ("\n【眼前】" + s.scene.split("】", 1)[-1] if s.scene else "\n【眼前】现在没有画面，看不见面前是谁、什么样。" if R.ASKS_TO_SEE.search(words) else "") + (R.fresh_view_hint(*s.fresh) if s.fresh else ""))
            return Y.instructions(Y.portrait(None, PROFILES[st]["brain"]), facts)
        if s.short and os.environ.get("FORM"):
            st = os.environ.get("STYLE", "annie")
            return (Q.BODY + (Q.WARM.get(st) or Q.STYLE[st] if os.environ.get("WARM") else Q.STYLE[st]) + Q.TALK + R.SOUNDS_HINT + R.clock_instructions(s.clock["now"]) + s.svc.hint("a") + speaker_hint(s.svc._partner("a"))
                    + ("\n【眼前】" + s.scene.split("】", 1)[-1] if s.scene else "") + (R.fresh_view_hint(*s.fresh) if s.fresh else "") + (Q.SIMPLE if os.environ["FORM"] == "simple" else Q.FORM))
        if s.short:
            facts = s.svc.hint("a")
            return (SHORT + R.SOUNDS_HINT + R.clock_instructions(s.clock["now"]) + facts + speaker_hint(s.svc._partner("a"))
                    + ("\n【眼前】" + s.scene.split("】", 1)[-1] if s.scene else "") + (R.fresh_view_hint(*s.fresh) if s.fresh else "") + ((SILENT if os.environ.get("SILENT") else "") + THINK_MOOD if os.environ.get("MOOD") else THINK_SHORT))
        persona, _ = session_instructions(os.environ.get("STYLE", "annie"), PROFILES, {}, None, physical_actions=True, self_notes="")
        text = R.visual_instructions(persona + tail(s.clock["now"]) + s.svc.hint("a") + WAKE_ADDRESS_INSTRUCTIONS + speaker_hint(s.svc._partner("a")), s.scene, fresh=bool(s.fresh))
        return text + (R.fresh_view_hint(*s.fresh) if s.fresh else "") + (THINK if s.think else "")

import prompts as Q
class RT:
    def __init__(s, model): s.model = model; s.sock = QwenRealtimeSocket(realtime_url(os.environ.get("ANNIE_REALTIME_URL") or DEFAULT_URL, model), KEY); s.sent = None; s.stale = []
    async def open(s, text):
        await s.sock.open(); await s.sock.send(session_update(text, 20, my_day=True, sleep=True)); s.sent = text
        async with asyncio.timeout(15):
            while True:
                e = await s.sock.recv()
                if e.get("type") == "session.updated": return
                if e.get("type") == "error": raise RuntimeError(str(e.get("error"))[:200])
    async def turn(s, text, instructions):
        if instructions != s.sent:
            await s.sock.send({"type": "session.update", "session": {"instructions": instructions}}); s.sent = instructions
        await s.sock.send({"type": "conversation.item.create", "item": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}})
        t = time.monotonic(); await s.sock.send({"type": "response.create", "response": {"modalities": ["text"]}})
        said, first, calls, rounds = "", None, [], 0; marks = []
        async with asyncio.timeout(60):
            while True:
                e = await s.sock.recv(); k = e.get("type")
                if k == "response.text.delta":
                    if first is None and e.get("delta"): first = time.monotonic() - t
                    said += e.get("delta", ""); marks.append((time.monotonic() - t, len(said)))
                elif k == "response.function_call_arguments.done": calls.append(e)
                elif k == "error": raise RuntimeError(str(e.get("error"))[:200])
                elif k == "response.done":
                    count(s.model, (e.get("response") or {}).get("usage"))
                    if not calls or rounds: break
                    rounds += 1
                    for c in calls:
                        out = s.day() if c.get("name") == "recall_my_day" else {"status": "accepted", "effect": "after_this_reply", "instruction": "只用一句很短的话答应。"}
                        await s.sock.send({"type": "conversation.item.create", "item": {"type": "function_call_output", "call_id": c.get("call_id"), "output": json.dumps(out, ensure_ascii=False)}})
                    calls = []; await s.sock.send({"type": "response.create", "response": {"modalities": ["text"]}})
        return said.strip(), first, marks
    async def close(s): await s.sock.close()

class Chat:
    def __init__(s, model): s.model, s.msgs = model, []
    async def open(s, text): pass
    async def turn(s, text, instructions):
        s.msgs.append({"role": "user", "content": text}); body = {"model": s.model, "stream": True, "stream_options": {"include_usage": True}, "temperature": 0.6 if "kimi" in s.model else 0.7, "max_tokens": 200, "enable_thinking": False,
              "messages": [{"role": "system", "content": instructions}, *s.msgs[-40:]]}
        t = time.monotonic(); said, first, marks = "", None, []
        async with http.stream("POST", BASE, json=body, headers={"Authorization": f"Bearer {KEY}"}) as r:
            if r.status_code != 200: raise RuntimeError(f"{s.model} {r.status_code} {(await r.aread())[:200]}")
            async for line in r.aiter_lines():
                if not line.startswith("data:") or line.endswith("[DONE]"): continue
                d = json.loads(line[5:]); count(s.model, d.get("usage"))
                for c in d.get("choices") or ():
                    x = (c.get("delta") or {}).get("content") or ""
                    if x and first is None: first = time.monotonic() - t
                    said += x; marks.append((time.monotonic() - t, len(said)))
        s.msgs.append({"role": "assistant", "content": said}); return said.strip(), first, marks
    async def close(s): pass
class Stub(Chat):
    async def turn(s, text, instructions): return "嗯，" + text[:6], 0.1, [(0.1, 3)]

SCENE_WHO = "【眼前画面，1人】你正看着{0}（在我面前）：站着，微笑。周围：展厅。"
async def one(label, name, seed, args):
    stub = args.provider == "stub"; store = RuntimeStore(Path(tempfile.mkdtemp()) / "x.db"); store.migrate()
    clock = {"now": T0 + seed * 3_600_000}; client = Client(stub); view = {"count": 1, "names": [], "gaze_name": None}
    rt = SimpleNamespace(store=store, robots={"a": SimpleNamespace(chat_id="booth", persona_id="annie")}, realtime={"a": client},
                         room_monitors={"a": SimpleNamespace(people_view=lambda: view)})
    svc = InnerLifeService(rt, alice_chat=Alice(stub) if args.kernel == "on" and not args.short else None, clock=lambda: clock["now"])
    if args.kernel == "off": svc._alice_card = lambda *a, **k: ("", False)
    if args.facts or args.short:   # 只留事实，不放 12 条口吻规定；受委屈那段照旧
        import annie_runtime.inner_life as IL
        full = getattr(IL, "_full_hint", None) or IL.authentic_register_hint; IL._full_hint = full
        IL.authentic_register_hint = lambda *a, **k: (lambda r: r if r[1] else (None, False))(full(*a, **k))
    await svc.start(); policy = EventPolicy(habituation=True); voice = Voice(svc, clock, args.think); voice.short = args.short; args.think = args.think or args.short
    kind, _, model = args.provider.partition(":"); link = {"rt": RT, "chat": Chat, "stub": Stub}[kind](model or "stub"); link.day = lambda: svc.my_day("a")
    async def calm():
        for _ in range(60):
            if not svc.tasks: return
            await asyncio.gather(*list(svc.tasks), return_exceptions=True)
    async def ask(prompt, shown, user=None):
        voice.words = prompt; text = voice.instructions(); hint = svc.hint("a")
        said, first, marks = await link.turn(prompt, text)
        inner = re.match(r"\s*【([^】]*)】\s*", said) if args.think else None
        spoken = said[inner.end():] if inner else said
        lead = next((t for t, n in marks if n > inner.end()), None) if inner else first
        rows.append({"shown": shown, "said": spoken.strip(), "inner": inner[1] if inner else None, "ttft": first, "speech_at": lead, "chars": len(text),
                     "hurt": "刚被对方嫌烦" in hint, "hint": hint})
        if user is not None:
            svc.on_turn("a", chat_id="booth", user_text=user, reply_text=spoken, input_mode="audio", client=client); await calm()
        voice.fresh = None
    async def event(ev, shown):
        row = policy.route(ev, robot_id="a", transport="room:x", identity={}, now_ms=clock["now"])
        svc.on_event("a", ev); await calm()
        if row["decision"] == "need_response": await ask(row["prompt"], shown)
        else: rows.append({"shown": shown + "（按策略不出声）", "said": "", "ttft": None})
    rows = []
    try:
        await link.open(voice.instructions())
        for step in DIALOGS[name]:
            act = step[0]; clock["now"] += 12_000
            if act == "who": client.who = step[1]; view["names"] = [step[1]] if step[1] else []; voice.scene = SCENE_WHO.format(step[1]) if step[1] else ""
            elif act == "see": voice.scene = step[1]
            elif act == "fresh": voice.fresh = (step[1], step[2])
            elif act == "gap":
                rows.append({"shown": f"（{step[1]} 分钟里没有人）", "said": "", "ttft": None}); client.who = None; view.update(count=0, names=[]); voice.scene = ""
                svc.tick(); clock["now"] += step[1] * 60_000; svc.tick(); await calm(); view["count"] = 1
                if os.environ.get("FRESH") and hasattr(link, "msgs"): link.msgs = [{"role": "user", "content": "（前情：刚才来过另一位访客，说话不太客气，已经走了。下面是新来的人。）"}, {"role": "assistant", "content": "【走了就走了】嗯。"}]
            elif act == "say": await ask(step[1], step[1], step[1])
            elif act == "arrive":
                client.who = step[1]; view["names"] = [step[1]]; voice.scene = SCENE_WHO.format(step[1])
                await event(NormalizedEvent(kind="vision.known_arrival", source="v", payload={"name": step[1]}, ts_ms=clock["now"], ttl_ms=10_000), f"（熟人{step[1]}走到她面前）")
            elif act == "touch":
                where = {1: "额头", 2: "鼻子", 3: "脸颊", 4: "肩膀"}[step[1]]; how = {1: "轻轻碰了", 3: "按了"}[step[2]]
                await event(NormalizedEvent(kind="sensor.touch", source="s", payload={"id": step[1], "level": step[2]}, ts_ms=clock["now"], ttl_ms=10_000), f"（有人{how}她的{where}）")
            elif act == "near": await event(NormalizedEvent(kind="sensor.radar", source="s", payload={"id": 5}, ts_ms=clock["now"], ttl_ms=10_000), "（有人凑到她跟前）")
    finally:
        await link.close(); await svc.close()
    out = HERE / "out" / label; out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}-{seed}.json").write_text(json.dumps({"dialog": name, "seed": seed, "provider": args.provider, "resent": client.resent, "rows": rows}, ensure_ascii=False, indent=1))

async def main():
    p = argparse.ArgumentParser(); p.add_argument("label"); p.add_argument("--kernel", default="on"); p.add_argument("--provider", default="stub")
    p.add_argument("--seeds", type=int, default=1); p.add_argument("--first", type=int, default=0); p.add_argument("--only"); p.add_argument("--think", action="store_true"); p.add_argument("--jobs", type=int, default=4); p.add_argument("--facts", action="store_true"); p.add_argument("--short", action="store_true")
    args = p.parse_args(); names = args.only.split(",") if args.only else list(DIALOGS); gate = asyncio.Semaphore(args.jobs); bad = []
    async def job(n, s):
        async with gate:
            for k in range(3):
                try: return await one(args.label, n, s, args)
                except Exception as exc:
                    if k == 2: bad.append(f"{n}-{s}: {type(exc).__name__} {str(exc)[:160]}")
                    await asyncio.sleep(3 * (k + 1))
    t = time.monotonic(); await asyncio.gather(*(job(n, s) for n in names for s in range(args.first, args.first + args.seeds))); await http.aclose()
    print(args.label, TREE.name, "用时", round(time.monotonic() - t), "秒", json.dumps(usage, ensure_ascii=False), "失败", bad)
if __name__ == "__main__": asyncio.run(main())
