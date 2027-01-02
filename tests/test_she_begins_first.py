"""She answers a touch, a reminder or a tool's result without waiting for the realtime model (12-31).

On real voice it opened such a response 1.6 to 1.9 s after it was asked, and there was nothing in it for
her: every tool is refused in a touch, and 74 of 74 tool turns on site needed no second tool.
Scripted provider and writer, no network."""

import asyncio
import json
import time

import annie_runtime.mouth as mouth_module
import pytest
from annie_core import NormalizedEvent
from annie_runtime.mouth import HER_REPLY

from tests.test_mouth import answer, created, kinds, settle, spoken, started, talk
from tests.test_smart_speaking import item
from tests.test_speaking_model import events, live, until

CANNED = "好的，我已经感受到了您的触碰，请问需要什么帮助呢？"
TOUCH = {"type": "response.create", "event_id": "annie_external_1", "lead": "alone"}
TOLD = {"type": "response.create", "lead": "first"}


def asked_for(provider):
    return [event for event in provider.sent if event["type"] == "response.create"]


def tool_result(call_id="c1", output='{"status":"ok"}'):
    return {"type": "conversation.item.create", "item": {
        "type": "function_call_output", "call_id": call_id, "output": output}}


def call(rid, call_id="c2", name="create_reminder"):
    return [{"type": "response.output_item.added", "response_id": rid,
             "item": {"id": f"fc_{call_id}", "type": "function_call", "name": name}},
            {"type": "response.function_call_arguments.done", "response_id": rid, "call_id": call_id,
             "name": name, "arguments": "{}"}]


def done(rid, status="completed"):
    return {"type": "response.done", "response": {"id": rid, "status": status, "output": []}}


# ---- alone: a touch, a smell, a reminder ----------------------------------------------------------
def test_a_touch_is_answered_without_asking_the_provider():
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["额头"] = "【害羞：好痒】哎，痒。"
        await mouth.send(item("有人碰了你的额头"))
        await mouth.send(dict(TOUCH))
        got = await heard()
        assert spoken(got) == "哎，痒。" and kinds(got)[0] == "created"
        rid = got[0]["response"]["id"]
        assert rid.startswith(HER_REPLY) and got[-1]["response"]["id"] == rid
        added = next(e for e in got if e["type"] == "response.output_item.added")
        assert added["thought"].mood == "害羞" and added["author"] == "writer"
        await settle()
        assert not asked_for(provider)
        # What happened and what she said to it still reach the provider's own memory, in that order.
        roles = [e["item"]["role"] for e in provider.sent if e["type"] == "conversation.item.create"]
        assert roles == ["user", "assistant"] and provider.sent[-1]["item"]["content"][0]["text"] == "哎，痒。"
        assert mouth.stats["first"] == mouth.stats["hers"] == 1 and mouth.asked is None
    talk(body)


@pytest.mark.parametrize("fault", ["fails", "silent", "slow"])
def test_with_nothing_to_say_the_provider_is_asked_after_all(monkeypatch, fault):
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["额头"] = {"fails": RuntimeError("down"), "silent": "【平静：嗯】"}.get(fault, "【平静：嗯】太晚了。")
        if fault == "slow":
            writer.gate = asyncio.Event()
        await mouth.send(item("有人碰了你的额头"))
        await mouth.send(dict(TOUCH))
        await asyncio.sleep(.06)
        assert asked_for(provider) == [{"type": "response.create", "event_id": "annie_external_1"}]
        provider.says(created("r1"), *answer("r1", CANNED))
        got = await heard()
        assert spoken(got) == CANNED and got[0]["response"]["id"] == "r1"
        assert mouth.stats["provider"] == 1 and mouth.stats["first"] == 0
    monkeypatch.setattr(mouth_module, "PATIENCE_S", .03)
    talk(body)


def test_words_that_come_while_the_provider_is_being_asked_are_still_hers(monkeypatch):
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["额头"], writer.gate = "【害羞：好痒】哎，痒。", asyncio.Event()
        await mouth.send(item("有人碰了你的额头"))
        await mouth.send(dict(TOUCH))
        await asyncio.sleep(.05)
        writer.gate.set()
        await settle()
        provider.says(created("r1"), *answer("r1", CANNED))
        assert spoken(await heard()) == "哎，痒。"
        with pytest.raises(asyncio.TimeoutError):
            await heard(until="response.created", wait=.03)  # once, not twice
    monkeypatch.setattr(mouth_module, "PATIENCE_S", .03)
    talk(body)


def test_somebody_who_begins_to_speak_goes_first():
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["额头"], writer.gate = "【害羞：好痒】哎，痒。", asyncio.Event()
        await mouth.send(item("有人碰了你的额头"))
        await mouth.send(dict(TOUCH))
        provider.says(started("i1"))
        got = await heard(until="error")
        # The same refusal the provider gives, so the runtime puts the event back in line.
        assert [e["type"] for e in got] == ["input_audio_buffer.speech_started", "error"]
        assert got[1]["error"]["event_id"] == "annie_external_1" and "while user is speaking" in got[1]["error"]["message"]
        writer.gate.set()
        with pytest.raises(asyncio.TimeoutError):
            await heard(wait=.05)
        assert not asked_for(provider) and mouth.asked is None
    talk(body)


def test_an_event_given_up_by_the_runtime_is_not_spoken():
    async def body(provider, writer, owner, mouth, heard):
        writer.gate = asyncio.Event()
        await mouth.send(item("有人碰了你的额头"))
        await mouth.send(dict(TOUCH))
        mouth.withdraw()
        writer.gate.set()
        with pytest.raises(asyncio.TimeoutError):
            await heard(wait=.05)
        assert mouth.asked is None and not asked_for(provider)
    talk(body)


# ---- first: she has just learnt something ---------------------------------------------------------
def test_she_says_what_a_tool_brought_and_the_providers_own_words_are_dropped():
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["查天气"] = "【开心：好天】明天晴，放心穿。"
        mouth.calls["c1"] = ("get_weather", "{}")
        await mouth.send(tool_result(output='{"text":"晴"}'))
        await mouth.send(dict(TOLD))
        got = await heard(until="response.text.done")
        assert spoken(got) == "明天晴，放心穿。" and asked_for(provider) == [{"type": "response.create"}]
        assert mouth.reply.expects  # the turn stays open: the provider may want another tool
        provider.says(created("r1"), *answer("r1", CANNED)[:2])
        rest = await heard()
        assert kinds(rest) == ["done"] and rest[-1]["response"]["id"] == got[0]["response"]["id"]
        await settle()
        assert {"type": "response.cancel"} in provider.sent
        provider.says(done("r1", "cancelled"))
        await settle()
        assert {"type": "conversation.item.delete", "item_id": "item_r1"} in provider.sent
        said = [e["item"]["content"][0]["text"] for e in provider.sent
                if e["type"] == "conversation.item.create" and e["item"].get("role") == "assistant"]
        assert said == ["明天晴，放心穿。"]  # told once
    talk(body)


def test_a_second_tool_still_runs_and_is_part_of_her_reply():
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["查天气"] = "【担心：要下雨】明天有雨。"
        mouth.calls["c1"] = ("get_weather", "{}")
        await mouth.send(tool_result(output='{"text":"雨"}'))
        await mouth.send(dict(TOLD))
        first = await heard(until="response.text.done")
        rid = first[0]["response"]["id"]
        provider.says(created("r1"), *call("r1"))
        called = await heard(until="response.function_call_arguments.done")
        assert {e["response_id"] for e in called} == {rid}  # the runtime knows only one reply
        with pytest.raises(asyncio.TimeoutError):
            await heard(wait=.03)  # not over before the call is
        provider.says(done("r1"))
        assert (await heard())[-1]["response"] == {"id": rid, "status": "completed", "output": [
            {"id": mouth.reply.item_id, "type": "message", "role": "assistant"}]}
        assert mouth.calls["c2"][0] == "create_reminder" and {"type": "response.cancel"} not in provider.sent
    talk(body)


@pytest.mark.parametrize("refused", [False, True])
def test_a_provider_that_never_answers_holds_nothing_up(monkeypatch, refused):
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["查天气"] = "【开心：好天】明天晴。"
        mouth.calls["c1"] = ("get_weather", "{}")
        await mouth.send(tool_result())
        await mouth.send(dict(TOLD))
        await heard(until="response.text.done")
        if refused:  # it used to bring the whole session down
            provider.says({"type": "error", "error": {
                "code": "invalid_value", "message": "Cannot create response while user is speaking"}})
        assert kinds(await heard(wait=.5)) == ["done"]
    monkeypatch.setattr(mouth_module, "CALL_WAIT_S", 5 if refused else .03)
    talk(body)


def test_cancelled_before_the_provider_opened_it_is_stopped_when_it_does():
    async def body(provider, writer, owner, mouth, heard):
        writer.answers["查天气"] = "【开心：好天】明天晴。"
        mouth.calls["c1"] = ("get_weather", "{}")
        await mouth.send(tool_result())
        await mouth.send(dict(TOLD))
        await heard(until="response.text.done")
        await mouth.send({"type": "response.cancel", "event_id": "x"})
        assert (await heard())[-1]["response"]["status"] == "cancelled"
        assert not [e for e in provider.sent if e["type"] == "response.cancel"]  # nothing runs there yet
        provider.says(created("r1"))
        await settle()
        assert {"type": "response.cancel"} in provider.sent
    talk(body)


# ---- seen from the runtime ------------------------------------------------------------------------
def test_a_touch_on_the_robot_never_reaches_the_provider_as_a_request(tmp_path):
    async def body(client, provider, writer):
        writer.answers["额头"] = "【害羞：好痒】哎，干嘛。"
        client.robot_runtime.events.route("a", NormalizedEvent(
            kind="sensor.pressure", source="t", payload={"id": 1, "level": 1}), "t")
        await until(lambda: any(e["text"] == "哎，干嘛。" and e["status"] == "completed"
                                for e in events(client, "turn.done")))
        assert not [e for e in provider.outbound if e["type"] == "response.create"]
        assert client.turn_id is None and client.response_id is None
        # She is free for the next one at once.
        writer.answers["鼻子"] = "【嫌弃：又来】别捏。"
        client.robot_runtime.events.route("a", NormalizedEvent(
            kind="sensor.pressure", source="t", payload={"id": 2, "level": 1}), "t")
        await until(lambda: any(e["text"] == "别捏。" for e in events(client, "turn.done")))
    live(tmp_path, body)


def test_queued_touch_keeps_the_original_uncertainty_and_leaves_no_wire_metadata(tmp_path):
    async def body(client, provider, writer):
        client.speech_active = True
        service = client.robot_runtime.events
        client.people_view = lambda: {"count": 2, "names": ["小吴", "小周"], "gaze_name": "小吴"}
        row = service.route("a", NormalizedEvent("sensor.pressure", {"id": 4, "level": 1}), "t")
        assert not writer.asked
        perceived, = events(client, "body.perceived")
        assert perceived["fact"] == {"kind": "touch", "part": "肩膀", "level": 1}
        assert "小吴" not in str(perceived)
        for level in (1, 0):
            service.route("a", NormalizedEvent("sensor.pressure", {"id": 4, "level": level}), "t")
        assert len(events(client, "body.perceived")) == 1
        await until(lambda: row["reason"] == "model_busy")
        client.people_view = lambda: {"count": 1, "names": ["小吴"], "gaze_name": "小吴"}
        client.speech_active = False
        service.wake("a")
        await until(lambda: writer.asked)
        assert "没看清是哪位" in writer.asked[-1][-1]["content"]
        assert "contact" not in str(provider.outbound) and "visitor_epoch" not in str(provider.outbound)
    live(tmp_path, body)


@pytest.mark.parametrize("age,active", [(30, True), (125, False), (None, False), (-60, False)])
def test_restore_preserves_history_without_renewing_an_expired_promise(tmp_path, age, active):
    async def body(client, provider, writer):
        created = time.time_ns() // 1_000_000 - age * 1000 if age is not None else None
        promise = "我拍你肩膀，你就说生日快乐"
        await client._restore_context({"chars_used": 30, "turns": [
            {"turn_id": "old", "user_text": promise, "assistant_text": "好呀。", "created_ms": created}]})
        assert promise in str(client.socket._messages("之前说了什么", False))
        assert "restored" not in str([e for e in provider.outbound if e["type"] == "conversation.item.create"])
        client.robot_runtime.events.route("a", NormalizedEvent("sensor.pressure", {"id": 4, "level": 1}), "t")
        await until(lambda: writer.asked)
        assert ("碰对了" in str(writer.asked[-1])) is active
        assert (promise in str(writer.asked[-1])) is active
    live(tmp_path, body)


def test_new_contact_does_not_inherit_a_previous_questions_close_up(tmp_path):
    async def body(client, provider, writer):
        client._vision_fresh = {"text": "手里有个橘子摆件", "at": time.monotonic(), "script": None}
        assert "这一问照这个答" in client.saying_prompt(False, "这是什么？")
        client.robot_runtime.events.route("a", NormalizedEvent("sensor.gas", {"level": 1}), "t")
        await until(lambda: writer.asked)
        prompt = writer.asked[-1][0]["content"]
        assert "橘子摆件" not in prompt and "这一问照这个答" not in prompt
        assert "闻到一股气味" in writer.asked[-1][-1]["content"]
    live(tmp_path, body)


def test_touch_checks_the_visitors_own_words_without_recording_instructions(tmp_path):
    async def body(client, provider, writer):
        service = client.robot_runtime.events
        await client.socket.send(item("待会儿我拍你肩膀，你就说生日快乐"))
        service.route("a", NormalizedEvent("sensor.pressure", {"id": 1, "level": 1}), "t")
        await until(lambda: events(client, "turn.done"))
        assert "不是说好的肩膀" in writer.asked[-1][-1]["content"]
        assert "不是说好的肩膀" not in str(provider.outbound)
        service.route("a", NormalizedEvent("sensor.pressure", {"id": 4, "level": 1}), "t")
        await until(lambda: len(events(client, "turn.done")) == 2)
        assert "不是说好的肩膀" not in str(writer.asked[-1])
        assert "碰对了" in writer.asked[-1][-1]["content"]
        service.route("a", NormalizedEvent("sensor.pressure", {"id": 2, "level": 1}), "t")
        await until(lambda: len(events(client, "turn.done")) == 3)
        assert "碰对了" not in str(writer.asked[-1]) and "不是说好的肩膀" not in str(writer.asked[-1])
    live(tmp_path, body)


def test_a_new_visitor_does_not_receive_the_previous_visitors_pending_touch(tmp_path):
    async def body(client, provider, writer):
        client.speech_active = True
        service = client.robot_runtime.events
        client.company = lambda: ("阿梨", 0)
        row = service.route("a", NormalizedEvent("sensor.pressure", {"id": 4, "level": 1}), "t")
        await until(lambda: row["reason"] == "model_busy")
        client.company = lambda: ("小周", 0)
        client.speech_active = False
        service.wake("a")
        await until(lambda: row["status"] == "dropped")
        assert row["reason"] == "visitor_changed" and not writer.asked
        assert "阿梨" not in str(service.snapshot("a"))
    live(tmp_path, body)


def test_a_greeting_waiting_for_quiet_does_not_block_a_touch(tmp_path):
    async def body(client, provider, writer):
        service = client.robot_runtime.events
        client._last_conversation_activity_t = time.monotonic()
        greet = service.route("a", NormalizedEvent("vision.known_arrival", {"name": "阿梨"}), "vision")
        await until(lambda: greet["reason"] == "conversation_active")
        writer.answers["肩膀"] = "【开心：碰一下】成交。"
        service.route("a", NormalizedEvent("sensor.pressure", {"id": 4, "level": 1}), "t")
        await until(lambda: events(client, "turn.done"))
        assert events(client, "turn.done")[0]["text"] == "成交。"
        assert greet["status"] == "waiting"
    live(tmp_path, body)


def test_words_spoken_into_a_touch_put_it_back_in_line(tmp_path):
    async def body(client, provider, writer):
        writer.answers["额头"], writer.gate = "【害羞：好痒】哎，干嘛。", asyncio.Event()
        service = client.robot_runtime.events
        row = service.route("a", NormalizedEvent(kind="sensor.pressure", source="t",
                                                 payload={"id": 1, "level": 1}), "t")
        await until(lambda: writer.asked)
        provider.inbound.put_nowait(started("i1"))
        await until(lambda: events(client, "external.deferred"))
        assert client.ready and row["status"] == "waiting" and row["reason"] == "user_speaking"
        assert client.socket.socket is provider  # the session was not torn down
    live(tmp_path, body)


@pytest.mark.parametrize("valid", [True, False])
def test_after_a_tool_she_goes_first_unless_the_call_was_turned_down(tmp_path, valid):
    async def body(client, provider, writer):
        writer.answers.update({"几点": "【平静：看看】嗯。", "用了": "【开心：看到了】三点整。"})
        for event in (started("i1"), {"type": "input_audio_buffer.speech_stopped", "item_id": "i1"},
                      created("r1"), {"type": "conversation.item.input_audio_transcription.completed",
                                      "item_id": "i1", "transcript": "你演示一下几点了"},
                      *call("r1", "c1", "preview_action"), done("r1")):
            if valid and event.get("arguments"):
                event = {**event, "arguments": json.dumps({"description": "抬头看钟"})}
            provider.inbound.put_nowait(event)
        await until(lambda: events(client, "tool.followup"), 2)
        assert events(client, "tool.result")[-1]["valid"] is valid
        wire = [e for e in provider.outbound if e["type"] == "response.create"]
        assert wire == [{"type": "response.create", "response": {"modalities": ["text"]}}]
        if valid:  # nothing has come from the provider yet
            await until(lambda: client.text == "三点整。")
        else:  # it may try the call again: she waits for that
            await asyncio.sleep(.05)
            assert not client.text
        provider.inbound.put_nowait(created("r2"))
        for event in answer("r2", CANNED):
            provider.inbound.put_nowait(event)
        await until(lambda: any(e["text"] == "三点整。" for e in events(client, "turn.done")))
    live(tmp_path, body)
