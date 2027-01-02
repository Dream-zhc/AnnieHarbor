"""Who writes which words: a fast model always, a slower one that reasons first for heavy talk and for
what she says of her own accord (12-31). Scripted provider and writers, no network."""

import asyncio
import json
import time
from types import SimpleNamespace

import annie_runtime.mouth as mouth_module
import httpx
import pytest
from annie_adapters.chat_stream import ChatStream
from annie_brain.event_policy import GAS_PROMPT, RADAR_PROMPT, EventPolicy
from annie_brain.saying import HEAVY, felt
from annie_core import NormalizedEvent
from annie_runtime.__main__ import speaking_options
from annie_runtime.mouth import Mouth

from tests.test_mouth import (
    Owner,
    Provider,
    Writer,
    answer,
    created,
    draft,
    final,
    settle,
    spoken,
    started,
    stopped,
)
from tests.test_speaking_model import events, live, until

CANNED = "听到这个消息我很遗憾，请您保重身体哦。"


class Smart(Writer):
    model = "smart"

    def __init__(self):
        super().__init__()
        self.budgets = []

    async def stream(self, messages, *, thinking_budget=None):
        self.budgets.append(thinking_budget)
        async for delta in super().stream(messages):
            yield delta


def talk(body, **options):
    async def run():
        provider, fast, smart, owner = Provider(), Writer(), Smart(), Owner()
        mouth = await Mouth(provider, fast, owner, smart=smart, **options).open()

        async def heard(until="response.done", wait=1.0):
            got = []
            while not got or got[-1]["type"] != until:
                got.append(await asyncio.wait_for(mouth.recv(), wait))
            return got
        try:
            await body(SimpleNamespace(provider=provider, fast=fast, smart=smart, owner=owner,
                                       mouth=mouth, heard=heard))
        finally:
            await mouth.close()
    asyncio.run(run())


def says(provider, text, item="i1", rid="r1"):
    provider.says(started(item), draft(item, text), stopped(item), created(rid), *answer(rid, CANNED),
                  final(item, text + "。"))


def item(text, role="user"):
    return {"type": "conversation.item.create", "item": {
        "type": "message", "role": role, "content": [{"type": "input_text", "text": text}]}}


def touch(part=1, level=1, policy=None):
    """The real prompt an admitted touch becomes."""
    row = (policy or EventPolicy()).route(
        NormalizedEvent(kind="sensor.pressure", source="t", payload={"id": part, "level": level}),
        robot_id="a", transport="t", identity={}, now_ms=1_000)
    return "【外部事件，非用户发言】" + row["prompt"]


# ---- heavy talk ------------------------------------------------------------------------------
def test_heavy_talk_is_answered_by_the_model_that_thinks_first():
    async def body(t):
        t.fast.answers["住院"] = "【心疼：一晚没睡】医院的事我不懂。"
        t.smart.answers["住院"] = "【心疼：刚才还闹他】……我不闹了。人怎么样了？"
        says(t.provider, "我爸昨晚住院了")
        got = await t.heard()
        assert spoken(got) == "……我不闹了。人怎么样了？"
        added = next(e for e in got if e["type"] == "response.output_item.added")
        assert (added["author"], added["thought"].text) == ("smart", "刚才还闹他")
        assert t.smart.budgets == [20] and t.smart.asked[0] == t.fast.asked[0]  # same prompt, short thought
        assert not t.owner.openings  # it was her turn already; and nothing was prepared of the other
        assert (t.mouth.stats["hers"], t.mouth.stats["smart"]) == (1, 1)
        assert t.mouth.lines[-1].text == "……我不闹了。人怎么样了？"
    talk(body)


@pytest.mark.parametrize("mood", ["开心", "平静", "委屈", "不舍", "惊讶"])
def test_light_talk_never_asks_the_slow_model(mood):
    assert mood not in HEAVY

    async def body(t):
        t.fast.answers["闹钟"] = f"【{mood}：又迟到】哟，它嫌你吵呗。"
        says(t.provider, "猫把闹钟拍地上了")
        assert spoken(await t.heard()) == "哟，它嫌你吵呗。"
        assert not t.smart.asked and t.mouth.stats["smart"] == 0
    talk(body)


@pytest.mark.parametrize("fault", ["late", "fails", "silent"])
def test_the_fast_answer_is_said_when_the_better_one_does_not_come(fault):
    async def body(t):
        t.fast.answers["手术"] = "【担心：明天就做】怕就对了，谁不怕啊。"
        t.smart.answers["手术"] = (RuntimeError("HTTP 429") if fault == "fails" else
                                 "【担心：嗯】" if fault == "silent" else "【担心：嗯】有人陪你去吗？")
        if fault == "late":
            t.smart.gate = asyncio.Event()
        says(t.provider, "我明天做手术")
        got = await t.heard()
        assert spoken(got) == "怕就对了，谁不怕啊。" and got[-1]["response"]["status"] == "completed"
        assert t.mouth.stats["provider"] == 0  # never as far back as the realtime model
        if fault == "late":  # and what comes afterwards is nobody's
            t.smart.gate.set()
            await settle()
            assert t.mouth.queue.empty() and "有人陪" not in str(t.mouth.lines)
    talk(body, heavy_wait=.03)


def test_always_smart_answers_every_person_but_no_touch_and_no_bystander():
    async def body(t):
        t.fast.answers.update({"闹钟": "【开心：又迟到】它嫌你吵呗。", "额头": "【害羞：好痒】哎。", "转得慢": "【旁人】"})
        t.smart.answers.update({"闹钟": "【得意：懂它】它这是替你请假呢。", "转得慢": "【平静：说我呢】我不慢。"})
        says(t.provider, "猫把闹钟拍地上了")
        assert spoken(await t.heard()) == "它这是替你请假呢。" and len(t.fast.asked) == 1
        await t.mouth.send(item(touch()))
        await t.mouth.send({"type": "response.create"})
        t.provider.says(created("r2"), *answer("r2", CANNED))
        assert spoken(await t.heard()) == "哎。" and len(t.smart.asked) == 1
        t.owner.crowded = True
        says(t.provider, "它这个头转得慢", "i3", "r3")
        got = await t.heard()
        assert got[-1]["aside"] is True and not spoken(got)
    talk(body, smart_always=True)


def test_ready_before_her_turn_it_costs_no_wait_at_all():
    async def body(t):
        t.owner.pause = 1.0
        t.fast.answers["裁员"] = "【心疼：怎么这样】啊？"
        t.smart.answers["裁员"] = "【心疼：才几个小时】上午才说的啊。"
        t.provider.says(started("i1"), draft("i1", "公司裁员了"))
        await asyncio.sleep(.03)
        assert t.owner.early == ["心疼"]  # her face does not wait for either
        assert t.owner.openings == ["上午才说的啊。"]  # her voice prepares only the one she will say
        t.provider.says(stopped("i1"), created("r1"), *answer("r1", CANNED), final("i1", "公司裁员了。"))
        assert spoken(await t.heard(wait=.2)) == "上午才说的啊。"
    talk(body, heavy_wait=5)


@pytest.mark.parametrize("fast", ["【心疼：不知说什么】", RuntimeError("cut off")])
def test_the_better_answer_does_not_need_the_fast_one(fast):
    async def body(t):
        async def stream(messages):  # a thought, and then nothing to say or a broken connection
            yield "【心疼：不知说什么】"
            if isinstance(fast, Exception):
                raise fast
        t.fast.stream = stream
        t.smart.answers["手术"] = "【担心：明天】有人陪你去吗？"
        says(t.provider, "我明天做手术")
        assert spoken(await t.heard()) == "有人陪你去吗？" and t.mouth.stats["provider"] == 0
    talk(body)


def test_a_better_answer_that_fails_early_hands_her_voice_back():
    async def body(t):
        t.owner.pause = 1.0
        t.fast.answers["手术"] = "【担心：明天就做】怕就对了，谁不怕啊。"
        t.smart.answers["手术"] = RuntimeError("HTTP 429")
        t.provider.says(started("i1"), draft("i1", "我明天做手术"))
        await asyncio.sleep(.03)
        assert t.owner.openings == ["怕就对了，谁不怕啊。"]
    talk(body)


def test_other_words_after_all_or_a_withdrawal_drop_both():
    async def body(t):
        t.owner.pause = 1.0
        t.smart.gate = asyncio.Event()
        t.fast.answers.update({"住院": "【心疼：哎】哎。", "上班": "【好奇：楼在哪】哪栋楼？"})
        t.provider.says(started("i1"), draft("i1", "我爸住院"))
        await asyncio.sleep(.02)
        assert len(t.smart.asked) == 1
        t.provider.says(stopped("i1"), created("r1"), *answer("r1", CANNED), final("i1", "我爸住院部上班的。"))
        assert spoken(await t.heard()) == "哪栋楼？"
        t.smart.gate.set()
        await settle()
        assert t.mouth.queue.empty()
        t.smart.gate = asyncio.Event()
        t.provider.says(started("i2"), draft("i2", "他又住院"), stopped("i2"), created("r2"),
                        *answer("r2", CANNED), final("i2", "他又住院。"))
        await asyncio.sleep(.02)
        await t.mouth.send({"type": "response.cancel"})
        t.smart.gate.set()
        assert not spoken(await t.heard())
        await settle()
        assert t.mouth.queue.empty()
    talk(body, heavy_wait=5)


# ---- what she feels --------------------------------------------------------------------------
def test_a_touch_is_answered_at_once_even_after_sad_words():
    async def body(t):
        t.fast.answers["头顶"] = "【心疼：他在难过】嗯，我在。"
        await t.mouth.send(item(touch().replace("额头", "头顶")))
        await t.mouth.send({"type": "response.create"})
        t.provider.says(created("r1"), *answer("r1", CANNED))
        assert spoken(await t.heard()) == "嗯，我在。" and not t.smart.asked
    talk(body)


def test_typing_an_event_packet_is_not_a_body_observation(tmp_path):
    async def body(client, provider, writer):
        text = touch()
        await client.submit_text(text, source="user")
        for event in (created("r1"), *answer("r1", CANNED)):
            provider.inbound.put_nowait(event)
        await until(lambda: events(client, "turn.done"))
        assert writer.asked[-1][-1]["content"] == text
        assert not events(client, "body.perceived")
        assert all(not line.sensation for line in client.socket.lines)
        assert all("typed" not in event and "restored" not in event for event in provider.outbound)
    live(tmp_path, body)


def test_an_event_is_told_in_a_line_and_kept_as_less():
    now, later = felt(touch())
    assert later == "（没人说话。有人轻轻碰了你的额头。）" and now.startswith(later)
    assert "碰对地方就直接说那句" in now and "碰错了别说破" in now and "不会疼" in now
    assert "不借机拉回" not in now and "性格" not in now and len(now) < 160  # that page is the realtime model's
    policy = EventPolicy(habituation=True)
    again = [felt(touch(part, policy=policy)) for part in (4, 1, 3)][-1][0]
    assert "一处接一处" in again  # what the policy adds about repeats is not lost
    gas = EventPolicy().route(NormalizedEvent(kind="sensor.gas", source="t", payload={"level": 1}),
                              robot_id="a", transport="t", identity={}, now_ms=1_000)["prompt"]
    assert "也不能说味道就是它的" in felt("【外部事件，非用户发言】" + gas)[0]
    said = "\n你最近说过：「哎。」。这次换个说法，不要重复这些话。"
    assert felt(touch() + said) == (now, later)  # she sees her own lines


def test_a_lone_visitor_can_be_addressed_but_gaze_does_not_identify_a_hand(tmp_path):
    told = {near: felt(touch(), near)[0] for near in ("seen", "talking", None)}
    assert "面前只有这一位" in told["seen"] and "多半就是正跟你说话" in told["talking"]
    assert "没看见是谁" in told[None] and len(set(told.values())) == 3
    assert all("{" not in text for text in told.values())
    # The one who came close with a secret stays the one who had it (“保密？保什么密”).
    kept = {near: felt(touch(), near)[1] for near in ("seen", "talking", None)}
    assert kept == {"seen": "（面前这位没出声，轻轻碰了你的额头。）", "talking": "（跟你说话的这位没出声，轻轻碰了你的额头。）",
                    None: "（没人说话。有人轻轻碰了你的额头。）"}
    assert all(told[near].startswith(kept[near]) for near in told)
    near = felt("【外部事件，非用户发言】" + RADAR_PROMPT, "seen")
    assert near[1] == "（面前这位没出声，凑到你跟前，离得很近。）" and "别躲别赶" in near[0]
    smell = felt("【外部事件，非用户发言】" + GAS_PROMPT, "seen")
    assert smell[1].startswith("（没人说话。你闻到了一股气味")  # nobody did that
    for event in (touch(), "【外部事件，非用户发言】" + RADAR_PROMPT):
        told_now, history = felt(event, "group")
        assert "没看清是哪位" in history and told_now.startswith(history)
        assert "面前这位" not in told_now and "{who}" not in told_now
        assert "别点名" in told_now and "别点名" not in history
    assert felt("【外部事件，非用户发言】" + GAS_PROMPT, "group") == smell

    async def body(client, provider, writer):
        assert client.who_is_near() is None
        client.robot.context_cache.append({"turn_source": "user", "created_ms": time.time_ns() // 1_000_000})
        assert client.who_is_near() == "talking"
        client.people_view = lambda: {"count": 0, "names": [], "gaze_name": None}
        assert client.who_is_near() is None  # she looks, and nobody is there
        client.people_view = lambda: {"count": 1, "names": [], "gaze_name": None}
        assert client.who_is_near() == "seen"
        client.people_view = lambda: {"count": 2, "names": ["小吴", "小周"], "gaze_name": "小吴"}
        assert client.who_is_near() == "group"
    live(tmp_path, body)


@pytest.mark.parametrize("prompt,kept", [
    ("【外部事件，非用户发言】现场情况：你认出阿梨刚来到你面前。按你的性格打招呼。", "（你认出阿梨刚来到你面前。）"),
    ("【真实到期的单次提醒，非用户当前发言。请合并成一段话】现在提醒：喝水", "（没人说话，是你自己开的口。）"),
    ("【内部主动交谈规划，非用户发言】自然说一句。话题：下雨", "（没人说话，是你自己开的口。）"),
])
def test_other_prompts_keep_their_wording_until_answered(prompt, kept):
    now, later = felt(prompt)
    assert later == kept and prompt.split("】", 1)[1].removeprefix("现场情况：") in now


def test_words_people_say_are_never_taken_for_an_event():
    assert felt("你好呀") is None and felt("【重要】别忘了") is None


def test_the_agreement_stays_in_view_and_the_stage_directions_do_not():
    async def body(t):
        t.fast.answers.update({"拍你": "【得意：等着】行。", "肩膀": "【开心：来了】生日快乐！"})
        says(t.provider, "待会我拍你你就喊生日快乐")
        await t.heard()
        for n in (2, 3):
            await t.mouth.send(item(touch(4)))
            await t.mouth.send({"type": "response.create"})
            t.provider.says(created(f"r{n}"), *answer(f"r{n}", CANNED))
            assert spoken(await t.heard()) == "生日快乐！"
        talked = t.fast.asked[-1]
        assert "喊生日快乐" in talked[1]["content"]
        assert talked[3]["content"] == "（没人说话。有人轻轻拍了你的肩膀。）"
        assert talked[-1]["content"].startswith(talked[3]["content"] + "\n")
    talk(body)


# ---- of her own accord -----------------------------------------------------------------------
def test_what_she_says_of_her_own_accord_comes_from_the_smart_one(monkeypatch):
    async def body(t):
        t.smart.answers["话题"] = "【无奈：一整天了】我脑门今天跟门铃似的。"
        t.smart.gate = asyncio.Event()
        await t.mouth.send(item("【内部主动交谈规划，非用户发言】自然说一句。话题：被碰了好几次"))
        await t.mouth.send({"type": "response.create", "own_idea": True})
        assert t.provider.sent[-1] == {"type": "response.create"}  # the mark is not the provider's business
        t.provider.says(created("r1"), *answer("r1", CANNED))
        await asyncio.sleep(.05)  # past the patience a person's words would get
        t.smart.gate.set()
        assert spoken(await t.heard()) == "我脑门今天跟门铃似的。"
        assert not t.fast.asked and t.smart.budgets == [None]  # its own, longer budget
        await t.mouth.send(item("在吗"))  # and only that once
        await t.mouth.send({"type": "response.create"})
        await settle()
        assert len(t.fast.asked) == 1
    monkeypatch.setattr(mouth_module, "PATIENCE_S", .02)
    talk(body)


def test_without_a_smart_model_everything_is_the_fast_ones():
    async def run():
        provider, fast, owner = Provider(), Writer(), Owner()
        mouth = await Mouth(provider, fast, owner).open()
        fast.answers["话题"] = "【心疼：嗯】外面下雨呢。"
        await mouth.send(item("【内部主动交谈规划，非用户发言】话题：下雨"))
        await mouth.send({"type": "response.create", "own_idea": True})
        await settle()
        assert len(fast.asked) == 1 and mouth.snapshot()["smart_model"] is None
        await mouth.close()
    asyncio.run(run())


def test_the_runtime_marks_only_her_own_thoughts_and_names_the_author(tmp_path):
    smart = Smart()

    async def closing():
        pass
    smart.close = closing

    async def body(client, provider, writer):
        writer.answers["额头"] = "【害羞：好痒】哎，干嘛。"
        writer.answers["肩膀"] = "生日快乐！"  # no mood prefix, still the writer's line
        smart.answers["一句想说"] = "【平静：这会儿静】今天挺安静。"
        route = client.robot_runtime.events.route
        for kind, transport, payload, author, said in (
                ("sensor.pressure", "t", {"id": 1, "level": 1}, "writer", "哎，干嘛。"),
                ("sensor.pressure", "t", {"id": 4, "level": 1}, "writer", "生日快乐！"),
                ("inner.thought", "inner:a", {"prompt": "你心里正有一句想说的话：好安静。"}, "smart", "今天挺安静。")):
            client._last_conversation_activity_t = -1e9
            route("a", NormalizedEvent(kind=kind, source="t", payload=payload), transport)
            await until(lambda said=said: any(e["text"] == said for e in events(client, "turn.done")))
            assert events(client, "reply.author")[-1]["model"] == author
        assert client.snapshot()["speaking_model"]["smart"] == 1
    live(tmp_path, body, smart_model=smart)


# ---- facts she may not invent ----------------------------------------------------------------
def test_details_the_picture_does_not_give_are_named_as_unseen(tmp_path):
    async def body(client, provider, writer):
        client.visual_observer = lambda: "【眼前画面，1人】你正看着一位朋友：手里拿着一件外套。"
        assert "就是没看清" in client.saying_prompt(False, "我手里这件外套啥颜色")
        assert "就是没看清" not in client.saying_prompt(False, "我中午吃了三碗饭")
    live(tmp_path, body)


def test_asked_what_she_can_do_she_is_told_what_is_really_there(tmp_path):
    async def body(client, provider, writer):
        asked = client.saying_prompt(False, "你都会做什么呀")
        assert "你会的：陪人聊天" in asked and "没列的就是不会" in asked
        assert "查天气" not in asked  # no weather service in this runtime
        client.weather = object()
        for words in ("你能干嘛", "做一下自我介绍", "你有什么功能"):
            assert "查天气" in client.saying_prompt(False, words)
        for words in ("我会做饭", "你能不能别闹", "这个能干什么用我不知道"):
            assert "你会的：" not in client.saying_prompt(False, words)
    live(tmp_path, body)


# ---- the wire and the settings ---------------------------------------------------------------
def reply_once(sent):
    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, text='data: {"choices":[{"delta":{"reasoning_content":"想"}}]}\n\n'
                                        'data: {"choices":[{"delta":{"content":"好"}}]}\n\ndata: [DONE]\n\n')
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_reasoning_is_asked_for_by_budget_and_never_returned():
    async def run():
        sent = []
        plain = ChatStream("k", model="m", client=reply_once(sent))
        smart = ChatStream("k", model="qwen4-max", thinking_budget=160, client=reply_once(sent))
        kimi = ChatStream("k", model="kimi-k3.1-pro", client=reply_once(sent))
        said = [[d async for d in stream] for stream in (
            plain.stream([]), smart.stream([]), smart.stream([], thinking_budget=50), kimi.stream([]))]
        assert said == [["好"]] * 4
        assert [(b["enable_thinking"], b.get("thinking_budget"), b["max_tokens"]) for b in sent] == [
            (False, None, 400), (True, 160, 560), (True, 50, 450), (False, None, 400)]
        assert "temperature" in sent[0] and "temperature" not in sent[3]
    asyncio.run(run())


LLM = {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "speaking": {
    "model": "fast", "smart": {"model": "smart", "thinking_budget": 160, "heavy_thinking_budget": 40,
                               "heavy_wait_ms": 1200}}}


def options(**env):
    return speaking_options({"enabled": True}, LLM, {"DASHSCOPE_API_KEY": "k", **env})


def test_the_smart_model_comes_from_the_file_and_can_be_left_out():
    got = options()
    assert (got["speaking_model"].model, got["speaking_model"].thinking_budget) == ("fast", 0)
    assert (got["smart_model"].model, got["smart_model"].thinking_budget) == ("smart", 160)
    assert got["heavy_talk"] == {"heavy_budget": 40, "heavy_wait": 1.2, "smart_always": False}
    assert options(ANNIE_SPEAKING_SMART_WHEN="always")["heavy_talk"]["smart_always"] is True
    with pytest.raises(ValueError, match="heavy 或 always"):
        options(ANNIE_SPEAKING_SMART_WHEN="sometimes")
    assert "smart_model" not in options(ANNIE_SPEAKING_SMART_MODEL="off")
    assert options(ANNIE_SPEAKING_SMART_MODEL="other")["smart_model"].model == "other"


@pytest.mark.parametrize("name,value", [("ANNIE_TEXT_CHAT", "qwen4"), ("ANNIE_REALTIME_DIRECTOR", "quick"),
                                        ("ANNIE_ASYNC_MIND", "1")])
def test_an_older_experiment_beside_it_is_refused_with_the_way_out(name, value):
    with pytest.raises(ValueError, match=name) as refused:
        options(**{name: value})
    assert "ANNIE_SPEAKING_MODEL_ENABLED=0" in str(refused.value)
    assert options(**{name: value, "ANNIE_SPEAKING_MODEL_ENABLED": "0"}) == {}
    assert options(ANNIE_TEXT_CHAT="realtime", ANNIE_REALTIME_DIRECTOR="off", ANNIE_ASYNC_MIND="0")
