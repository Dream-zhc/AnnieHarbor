"""The realtime model listens, a text model speaks (annie_runtime.mouth). No network: a scripted
provider on one side, a scripted writer on the other."""

import asyncio

import annie_runtime.mouth as mouth_module
import pytest
from annie_runtime.mouth import Mouth


class Provider:
    """The realtime socket: what the test puts in comes out of recv(), sends are recorded."""

    def __init__(self):
        self.incoming, self.sent = asyncio.Queue(), []

    async def open(self):
        return self

    async def recv(self):
        event = await self.incoming.get()
        if isinstance(event, Exception):
            raise event
        return event

    async def send(self, event):
        self.sent.append(event)

    async def close(self):
        pass

    def says(self, *events):
        for event in events:
            self.incoming.put_nowait(event)


class Writer:
    model = "writer"

    def __init__(self):
        self.asked, self.answers, self.gate = [], {}, None

    async def stream(self, messages):
        self.asked.append(messages)
        latest = messages[-1]["content"]  # the key said last decides
        answer = max(((latest.rfind(key), text) for key, text in self.answers.items() if key in latest),
                     key=lambda found: found[0], default=(0, "【平静：嗯】好。"))[1]
        if self.gate is not None:
            await self.gate.wait()
        if isinstance(answer, Exception):
            raise answer
        for i in range(0, len(answer), 3):
            yield answer[i:i + 3]
            await asyncio.sleep(0)


class Owner:
    def __init__(self):
        self.pause, self.who, self.crowded = None, ("张三", 0), False
        self.drafts, self.early, self.openings = [], [], []

    def saying_prompt(self, crowded, words):
        return "拥挤" if crowded else "平时"

    def is_crowded(self):
        return self.crowded

    def company(self):
        return self.who

    def same_company(self, tag):
        return tag == self.who

    def clean_words(self, text):
        return text.replace("小爱你", "小安妮")

    def quiet_for(self):
        return self.pause

    def on_draft(self, text, item_id):
        self.drafts.append(text)

    def on_early_thought(self, thought, item_id):
        self.early.append(thought.mood)

    def on_opening(self, text, thought):
        self.openings.append(text)

    def on_words(self, text, item_id, began):
        pass

    def awaits_look(self, item_id, words):
        return False

    def who_is_near(self):
        return None


def started(item):
    return {"type": "input_audio_buffer.speech_started", "item_id": item}


def draft(item, text):
    return {"type": "conversation.item.input_audio_transcription.delta", "item_id": item, "text": text, "stash": ""}


def stopped(item, **more):
    return {"type": "input_audio_buffer.speech_stopped", "item_id": item, **more}


def final(item, text):
    return {"type": "conversation.item.input_audio_transcription.completed", "item_id": item, "transcript": text}


def created(rid):
    return {"type": "response.created", "response": {"id": rid}}


def answer(rid, text, item=None, status="completed"):
    item = item or f"item_{rid}"
    return [{"type": "response.output_item.added", "response_id": rid,
             "item": {"id": item, "type": "message", "role": "assistant"}},
            {"type": "response.text.delta", "response_id": rid, "delta": text},
            {"type": "response.text.done", "response_id": rid, "text": text},
            {"type": "response.done", "response": {"id": rid, "status": status, "output": [
                {"id": item, "type": "message", "role": "assistant"}]}}]


def spoken(events):
    return "".join(e["delta"] for e in events if e["type"] == "response.text.delta")


def kinds(events):
    return [e["type"].removeprefix("response.") for e in events if e["type"].startswith("response.")]


def talk(body):
    async def run():
        provider, writer, owner = Provider(), Writer(), Owner()
        mouth = await Mouth(provider, writer, owner).open()

        async def heard(count=None, until="response.done", wait=1.0):
            events = []
            while True:
                events.append(await asyncio.wait_for(mouth.recv(), wait))
                if events[-1]["type"] == until or count and len(events) == count:
                    return events
        try:
            await body(provider, writer, owner, mouth, heard)
        finally:
            await mouth.close()
    asyncio.run(run())


async def settle(times=12):
    for _ in range(times):
        await asyncio.sleep(0)


def test_her_words_go_out_in_place_of_the_providers():
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["心情"] = "【得意：夸我呢】还行吧。"
        provider.says(started("i1"), draft("i1", "你今天心情咋样"), stopped("i1"), created("r1"),
                      *answer("r1", "作为一个机器人，我没有心情，但很高兴为您服务。"), final("i1", "你今天心情咋样？"))
        events = await heard()
        assert spoken(events) == "还行吧。" and "为您服务" not in str(events)
        assert kinds(events)[0] == "created" and kinds(events)[1] == "output_item.added"
        added = next(e for e in events if e["type"] == "response.output_item.added")
        assert added["thought"].mood == "得意" and added["response_id"] == "r1"
        done = events[-1]["response"]
        assert done["id"] == "r1" and done["status"] == "completed"
        assert [item["id"] for item in done["output"]] == [added["item"]["id"]]
        await settle()
        # The provider forgets its own answer and remembers hers, under the id the runtime knows.
        assert provider.sent[0] == {"type": "conversation.item.delete", "item_id": "item_r1"}
        kept = provider.sent[1]["item"]
        assert kept["id"] == added["item"]["id"] and kept["content"][0]["text"] == "还行吧。"
    talk(body)


def test_she_thinks_ahead_but_says_nothing_before_the_transcript_is_final():
    async def body(provider, writer, owner, mouth, heard):
        owner.pause = 1.0
        writer.answers["挠"] = "【好奇：又挠了】哟，又挠了？挠成啥样了？"
        provider.says(started("i1"), draft("i1", "我们家猫又把沙发挠"))
        await asyncio.sleep(.02)
        assert owner.drafts == ["我们家猫又把沙发挠"] and owner.early == ["好奇"]
        assert owner.openings == ["哟，又挠了？"]  # her voice may get ready
        provider.says(stopped("i1"), created("r1"), *answer("r1", "猫咪抓挠沙发是正常的天性行为哦。"))
        with pytest.raises(asyncio.TimeoutError):
            await heard(until="response.text.delta", wait=.05)
        provider.says(final("i1", "我们家猫又把沙发挠了。"))
        assert spoken(await heard()) == "哟，又挠了？挠成啥样了？"
        assert len(writer.asked) == 1 and mouth.stats["ahead"] == 1
        assert writer.asked[0][-1]["content"] == "我们家猫又把沙发挠"
    talk(body)


def test_stop_event_cannot_bypass_draft_budget_or_block_the_corrected_answer(monkeypatch):
    monkeypatch.setattr(mouth_module, "MAX_STARTS", 1)

    async def body(provider, writer, owner, mouth, heard):
        owner.pause = 1.0
        writer.answers["再来"] = "【开心：好啊】再来一局！"
        provider.says(started("i1"), draft("i1", "我先回去了"))
        await settle()
        provider.says(draft("i1", "等一下我改主意了"), stopped("i1"))
        await settle()
        assert len(writer.asked) == 1 and len(owner.drafts) == 1
        provider.says(created("r1"), *answer("r1", "那就这样，慢走。"), final("i1", "再来一局吧"))
        assert spoken(await heard()) == "再来一局！"
        assert len(writer.asked) == 2
    talk(body)


def test_a_different_ending_sends_her_back_to_think():
    async def body(provider, writer, owner, mouth, heard):
        owner.pause = 1.0
        writer.answers.update({"有点傻": "【生气：谁傻】你才傻。", "有点": "【好奇：有点啥】有点什么？"})
        provider.says(started("i1"), draft("i1", "你今天看着有点"))
        await asyncio.sleep(.02)
        provider.says(stopped("i1"), created("r1"), *answer("r1", "谢谢您的反馈，我会继续努力的。"),
                      final("i1", "你今天看着有点傻。"))
        assert spoken(await heard()) == "你才傻。" and mouth.stats["again"] == 1
        assert owner.openings[:2] == ["有点什么？", ""]  # what her voice had prepared is let go
    talk(body)


def test_while_the_user_is_still_talking_she_waits(monkeypatch):
    monkeypatch.setattr(mouth_module, "LOOK_AGAIN_S", .01)

    async def body(provider, writer, owner, mouth, heard):
        owner.pause = 0.0
        provider.says(started("i1"), draft("i1", "我跟你说"), draft("i1", "我跟你说个事儿"))
        await asyncio.sleep(.05)
        assert not writer.asked
        owner.pause = .5
        await asyncio.sleep(.05)
        assert len(writer.asked) == 1
        provider.says(draft("i1", "我跟你说个事儿，我们家猫"))  # they go on: that thought is void
        await asyncio.sleep(.05)
        assert [m[-1]["content"] for m in writer.asked] == ["我跟你说个事儿", "我跟你说个事儿，我们家猫"]
    talk(body)


def test_a_tool_call_stays_the_providers_and_she_says_what_it_brought():
    async def body(provider, writer, owner, mouth, heard):
        call = {"type": "response.function_call_arguments.done", "response_id": "r1", "call_id": "c1",
                "name": "look_up", "arguments": '{"query":"展台"}'}
        provider.says(started("i1"), draft("i1", "这个展台有什么"), stopped("i1"), created("r1"),
                      {"type": "response.output_item.added", "response_id": "r1",
                       "item": {"id": "f1", "type": "function_call"}}, call,
                      {"type": "response.done", "response": {"id": "r1", "status": "completed", "output": []}},
                      final("i1", "这个展台有什么？"))
        assert call in await heard()
        writer.answers["结果"] = "【得意：这我熟】有三样好玩的。"
        await mouth.send({"type": "conversation.item.create", "item": {
            "type": "function_call_output", "call_id": "c1", "output": '{"facts":["三样"]}'}})
        await mouth.send({"type": "response.create"})
        provider.says(created("r2"), *answer("r2", "根据查询结果，展台共有三样展品可供参观。"))
        assert spoken(await heard()) == "有三样好玩的。"
        learnt = writer.asked[-1][-1]["content"]
        assert "查资料" in learnt and "三样" in learnt and "展台" in learnt
    talk(body)


@pytest.mark.parametrize("fault", ["fails", "late", "silent"])
def test_the_providers_answer_goes_out_when_she_has_none(monkeypatch, fault):
    monkeypatch.setattr(mouth_module, "PATIENCE_S", .03)

    async def body(provider, writer, owner, mouth, heard):
        writer.answers["在吗"] = (RuntimeError("HTTP 500: busy") if fault == "fails" else
                                "【平静：嗯】" if fault == "silent" else "【平静：嗯】在。")
        if fault == "late":
            writer.gate = asyncio.Event()
        provider.says(started("i1"), draft("i1", "你在吗"), stopped("i1"), created("r1"),
                      *answer("r1", "我在呢，有什么事儿吗？说来听听。"), final("i1", "你在吗？"))
        events = await heard()
        assert spoken(events) == "我在呢，有什么事儿吗？说来听听。"
        assert events[-1]["response"]["output"][0]["id"] == "item_r1"
        assert mouth.lines[-1].text == "我在呢，有什么事儿吗？说来听听。"  # she remembers saying it
        assert mouth.snapshot()["provider"] == 1
    talk(body)


def test_bystanders_get_no_answer_when_people_are_talking_around_her():
    async def body(provider, writer, owner, mouth, heard):
        owner.crowded = True
        writer.answers["转得慢"] = "【旁人】"
        provider.says(started("i1"), draft("i1", "它这个头转得慢"), stopped("i1"), created("r1"),
                      *answer("r1", "头转得慢可能是因为电机限速了呢。"), final("i1", "它这个头转得慢。"))
        events = await heard()
        assert events[-1]["aside"] is True and not spoken(events)
        assert writer.asked[0][0]["content"] == "拥挤"
    talk(body)


def test_interrupted_she_remembers_what_was_heard():
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["故事"] = "【开心：讲故事】从前有只猫，它特别聪明，聪明到能统治整个小区。"
        provider.says(started("i1"), draft("i1", "讲个故事"), stopped("i1"), created("r1"),
                      *answer("r1", "好的，下面为您讲述一个关于小猫的故事。"), final("i1", "讲个故事。"))
        events = await heard()
        item = events[-1]["response"]["output"][0]["id"]
        await settle()
        mouth.cut_off({item}, "从前有只猫，")
        await mouth.send({"type": "conversation.item.delete", "item_id": item})
        assert provider.sent[-1] == {"type": "conversation.item.delete", "item_id": item}
        await mouth.send({"type": "conversation.item.create", "item": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": "接着讲"}]}})
        await mouth.send({"type": "response.create"})
        await settle()
        said = writer.asked[-1][-2]["content"]
        assert said.endswith("从前有只猫，——（话没说完就被打断了）")
    talk(body)


def test_cancelling_stops_her_and_only_a_running_provider():
    async def body(provider, writer, owner, mouth, heard):
        writer.gate = asyncio.Event()
        provider.says(started("i1"), draft("i1", "讲个故事"), stopped("i1"), created("r1"),
                      answer("r1", "从前有座山，山里有座庙，庙里有个老和尚。")[1])
        await heard(until="response.created")
        await mouth.send({"type": "response.cancel", "event_id": "e1"})
        assert provider.sent[-1]["type"] == "response.cancel"
        done = (await heard())[-1]["response"]
        assert done["status"] == "cancelled" and done["output"] == []
        provider.says({"type": "response.done", "response": {"id": "r1", "status": "cancelled", "output": []}})
        await settle()
        sent = len(provider.sent)
        await mouth.send({"type": "response.cancel", "event_id": "e2"})  # nothing runs any more
        assert len(provider.sent) == sent
        writer.gate.set()
        await settle()
        assert mouth.queue.empty()  # and what she was thinking is never said
    talk(body)


def test_someone_new_is_not_told_what_the_last_visitor_said():
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["傻"] = "【生气：骂谁呢】你才傻。"
        provider.says(started("i1"), draft("i1", "你真傻"), stopped("i1"), created("r1"),
                      *answer("r1", "请您文明用语，谢谢您的配合与理解。"), final("i1", "你真傻。"))
        await heard()
        owner.who = ("李四", 0)
        provider.says(started("i2"), draft("i2", "好久不见"), stopped("i2"), created("r2"),
                      *answer("r2", "好久不见！刚才你骂我我还记着呢。"), final("i2", "好久不见。"))
        await heard()
        seen = str(writer.asked[-1])
        assert "傻" not in seen and "新来的人" in seen
        owner.who = ("张三", 0)  # and when the first one comes back, she knows him
        await mouth.send({"type": "response.create"})
        await settle()
        assert "你真傻" in str(writer.asked[-1])
    talk(body)


def test_dropped_speech_and_withdrawn_items_leave_no_trace():
    async def body(provider, writer, owner, mouth, heard):
        owner.pause = 1.0
        provider.says(started("i1"), draft("i1", "咳咳咳"), stopped("i1", reason="turn_invalid"))
        await heard(count=3)
        assert mouth.utterance is None
        provider.says(final("i1", "咳咳咳。"))  # its transcript still comes
        await heard(count=1)
        assert not mouth.lines
        provider.says(started("i2"), draft("i2", "他说了什么"), stopped("i2"), final("i2", "他说了什么。"))
        await heard(count=4)
        await mouth.send({"type": "conversation.item.delete", "item_id": "i2"})
        assert not mouth.lines and provider.sent[-1]["item_id"] == "i2"
    talk(body)


def created_items(provider):
    return [e["item"]["id"] for e in provider.sent if e["type"] == "conversation.item.create"]


def deleted_items(provider):
    return [e["item_id"] for e in provider.sent if e["type"] == "conversation.item.delete"]


@pytest.mark.parametrize("told", [False, True])
@pytest.mark.parametrize("fault", [None, RuntimeError("down")])
def test_an_answer_to_words_that_were_not_for_her_was_never_said(told, fault):
    """Her answer is ready with the transcript; the runtime decides against it before reading it."""
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["晚饭"] = fault or "【好奇：问我吗】我又不吃饭。"
        provider.says(started("i1"), draft("i1", "妈，晚饭吃什么"), stopped("i1"), created("r1"),
                      *answer("r1", "晚饭可以吃一碗热腾腾的面条，营养又美味。"), final("i1", "妈，晚饭吃什么？"))
        await heard(until="conversation.item.input_audio_transcription.completed")
        if told:
            await settle()
        await mouth.send({"type": "conversation.item.delete", "item_id": "i1"})
        await settle()
        assert not mouth.lines and mouth.stats["hers"] == mouth.stats["provider"] == 0
        assert {"i1", "item_r1"} <= set(deleted_items(provider))
        assert set(created_items(provider)) <= set(deleted_items(provider))
    talk(body)


def test_words_taken_back_before_an_answer_began_get_none():
    async def body(provider, writer, owner, mouth, heard):
        writer.gate = asyncio.Event()
        provider.says(started("i1"), draft("i1", "妈，晚饭吃什么"), stopped("i1"), final("i1", "妈，晚饭吃什么？"))
        await heard(count=4)
        await mouth.send({"type": "conversation.item.delete", "item_id": "i1"})
        provider.says(created("r1"))
        assert (await heard())[-1]["response"]["status"] == "cancelled"
        await settle()
        assert provider.sent[-1]["type"] == "response.cancel" and len(writer.asked) == 1
        provider.says(*answer("r1", "晚饭可以吃一碗热腾腾的面条。", status="cancelled"))
        await settle()
        assert mouth.queue.empty() and not mouth.lines
    talk(body)


def test_a_reply_cancelled_before_it_was_read_was_never_said():
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["左边"] = "【好奇：看看】左边好像有个人。"
        provider.says(started("i1"), draft("i1", "左边有什么"), stopped("i1"), created("r1"),
                      *answer("r1", "很抱歉，我无法看到您左边的画面呢。"), final("i1", "左边有什么？"))
        await heard(until="conversation.item.input_audio_transcription.completed")
        await mouth.send({"type": "response.cancel"})
        await settle()
        assert [line.role for line in mouth.lines] == ["user"]  # the question stands
        assert "item_r1" in deleted_items(provider) and set(created_items(provider)) <= set(deleted_items(provider))
    talk(body)


def test_cut_off_while_still_writing_the_provider_is_told_nothing_half_done():
    async def body(provider, writer, owner, mouth, heard):
        provider.says(started("i1"), draft("i1", "讲个故事"), stopped("i1"), created("r1"),
                      *answer("r1", "好的，下面为您讲述一个关于小猫的故事。"))
        story = "【开心：讲故事】从前有只猫，" + "它跳过一条河，" * 60
        writer.answers["故事"] = story
        provider.says(final("i1", "讲个故事。"))
        events = await heard(until="response.text.delta")
        item = next(e["item"]["id"] for e in events if e["type"] == "response.output_item.added")
        assert not mouth.reply.closed
        await mouth.send({"type": "response.cancel"})
        mouth.cut_off({item}, "从前有只猫，")  # as the runtime does, in one breath
        await settle()
        assert not created_items(provider) and deleted_items(provider) == ["item_r1"]
        assert [(line.text, line.cut) for line in mouth.lines if line.role == "assistant"] == [("从前有只猫，", True)]
    talk(body)


def test_errors_of_its_own_requests_do_not_reach_the_runtime():
    async def body(provider, writer, owner, mouth, heard):
        mouth._deleting["item_x"] = 0
        mouth._cancelled_at = mouth.clock()
        provider.says({"type": "error", "error": {"message": "Cannot find item with id: item_x."}},
                      {"type": "error", "error": {"message": "Conversation has no active response."}},
                      {"type": "error", "error": {"message": "Cannot find item with id: item_y."}})
        events = await heard(count=1)
        assert "item_y" in events[0]["error"]["message"]  # the runtime's own, still its business
        provider.says(ConnectionError("gone"))
        for _ in range(2):
            with pytest.raises(ConnectionError):
                await mouth.recv()
    talk(body)


def test_a_second_listener_only_gets_public_lines_even_without_a_new_audience_epoch():
    async def body(provider, writer, owner, mouth, heard):
        owner.who_is_near = lambda: "seen"
        owner.same_company = lambda _tag: True  # the same audience epoch
        mouth._remember(mouth_module.Line("user", "下周我要辞职，先保密"))
        mouth._remember(mouth_module.Line("assistant", "不说出去。"))
        owner.who_is_near = lambda: "group"
        mouth._remember(mouth_module.Line("user", "比比谁先笑"))
        contact = {"near": "group", "fact": {"kind": "touch", "part": "额头", "level": 1},
                   "repetition": "fresh"}
        mouth._item_sent({"role": "user", "content": [{"text": "事件"}]}, contact)
        visible = str(mouth._messages(None, False))
        assert "辞职" not in visible and "不说出去" not in visible and "比比谁先笑" in visible
        assert "好几个人" in visible and "已经走了" not in visible
        owner.who_is_near = lambda: "seen"
        assert "辞职" in str(mouth._messages("还记得我的事吗", False))
    talk(body)


def test_an_event_or_tool_note_cannot_become_the_visitors_request():
    async def body(provider, writer, owner, mouth, heard):
        owner.saying_prompt = lambda _, asked: asked
        mouth._remember(mouth_module.Line("user", "查天气", spoken=False))
        assert mouth._messages("今天好吗", False)[0]["content"] == "今天好吗"
        mouth._remember(mouth_module.Line("user", "我们聊两句"))
        assert mouth._messages(None, False)[0]["content"] == "我们聊两句"
        mouth._remember(mouth_module.Line("assistant", "你先说。",
                                         thought=mouth_module.saying.Thought("好奇", "猜她要换工作")))
        messages = mouth._messages("你呢", False)
        assert "猜她要换工作" not in str(messages) and "你先说" in str(messages) and "好奇" in str(messages)
    talk(body)


def test_restored_talk_and_events_reach_the_writer_as_the_provider_sees_them():
    async def body(provider, writer, owner, mouth, heard):
        for role, text in (("user", "我叫海超"), ("assistant", "记住啦。"), ("user", "【现场】有人碰了你的额头")):
            await mouth.send({"type": "conversation.item.create", "item": {
                "type": "message", "role": role, "content": [{"type": "input_text", "text": text}]}})
        writer.answers["额头"] = "【害羞：好痒】哎，痒。"
        await mouth.send({"type": "response.create"})
        assert [e["type"] for e in provider.sent] == ["conversation.item.create"] * 3 + ["response.create"]
        provider.says(created("r1"), *answer("r1", "您好，检测到您触碰了我的额头部位。"))
        assert spoken(await heard()) == "哎，痒。"
        assert [m["role"] for m in writer.asked[0]] == ["system", "user", "assistant", "user"]
        assert writer.asked[0][2]["content"].endswith("】记住啦。")
    talk(body)
