"""12-25: she stopped answering people in the middle of a talk, and waited for replies that never came.

Real sentences on the real models: docs/开发记录/2026-12-25/ on claude/ears-and-mouth."""

import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from annie_adapters.addressee import AddresseeJudge
from annie_brain.decision_policy import ADDRESSEE_SYSTEM_FOLLOWUP, ADDRESSEE_SYSTEM_IDLE
from annie_runtime.display import build_display_message

from tests.test_decision_model import followup
from tests.test_live_issues_1020 import live
from tests.test_wake_call_recovery import kinds, say, sent


class Judge:
    model = "judge"

    def __init__(self, *answers):
        self.answers, self.asked, self.gate = list(answers), [], None

    async def judge(self, system, user):
        self.asked.append((system, json.loads(user)["当前这句话"]))
        answer = self.answers.pop(0)
        if self.gate is not None:
            await self.gate.wait()
        if isinstance(answer, Exception):
            raise answer
        return answer, .9


async def until(check):
    for _ in range(100):
        if check():
            return
        await asyncio.sleep(.01)
    raise AssertionError("waited in vain")


def test_the_wait_for_an_answer_counts_from_her_last_audible_word(tmp_path):
    async def body(_rt, client):
        now = time.monotonic()
        client._last_reply_t = now - 40  # a long story: its text was ready 40 s ago
        client.speech = SimpleNamespace(_last_receipt_t=now - 3, turn_id=None)
        judge = client.addressee_judge = Judge("robot", "robot", "robot")
        await client._decide_addressee("我中午吃了三碗饭", "i1")
        client.speech._last_receipt_t = now - 30
        await client._decide_addressee("我中午吃了三碗饭", "i2")
        client.pending_audio_item_id, client._last_provider_speech_started_t = "i3", now - 20
        await client._decide_addressee("我中午吃了三碗饭", "i3")  # their own long sentence does not count
        assert [system for system, _text in judge.asked] == [
            ADDRESSEE_SYSTEM_FOLLOWUP, ADDRESSEE_SYSTEM_IDLE, ADDRESSEE_SYSTEM_FOLLOWUP]
        client.pending_audio_item_id = client.speech = None
    live(tmp_path, body)


def test_an_unclear_line_after_her_long_question_still_answers_it(tmp_path):
    class Unclear:
        async def ask(self, _state, _questions):
            return {"to": {"choice": "unclear", "confidence": .2}}

    async def body(_rt, client):
        now = time.monotonic()
        client.decision = Unclear()
        client._last_reply_t, client._last_reply_text = now - 25, "……讲完啦。你喜欢哪一段呀？"
        client.speech = SimpleNamespace(_last_receipt_t=now - 2, turn_id=None)
        assert await client._decide_addressee("嗯，后面那个", "i1") == "robot"
        client.speech._last_receipt_t = now - 20
        assert await client._decide_addressee("嗯，后面那个", "i2") == "not_robot"
        client.speech = None
    live(tmp_path, body)


@pytest.mark.parametrize("wake_word", [False, True])
def test_the_judge_is_asked_when_the_turn_ends_and_its_answer_is_there_with_the_transcript(tmp_path, wake_word):
    async def body(_rt, client):
        client.addressee_enabled = True
        if wake_word:
            followup(client)
        judge = client.addressee_judge = Judge("robot", "robot", "other")
        await say(client, "i1", draft="我们家猫又把沙发挠")
        assert judge.asked == []  # started on its own task, she goes on listening
        await until(lambda: len(judge.asked) == 1)
        g = client.robot.generation
        await client.handle({"type": "conversation.item.input_audio_transcription.completed",
                             "item_id": "i1", "transcript": "我们家猫，又把沙发挠了。"}, g)
        await until(lambda: kinds(client, "turn.started"))
        assert len(judge.asked) == 1 and kinds(client, "addressee.decided")[-1]["verdict"] == "robot"
        client._finish("completed")
        if wake_word:
            followup(client)
        # The draft was wrong: what counts is what they said.
        await say(client, "i2", draft="你把灯打开", final="老张你把那个灯打开一下。")
        await until(lambda: len(kinds(client, "addressee.decided")) == 2)
        assert [text for _system, text in judge.asked[1:]] == ["你把灯打开", "老张你把那个灯打开一下。"]
        assert kinds(client, "addressee.decided")[-1]["verdict"] == "not_robot" and not client.turn_id
    live(tmp_path, body)


def test_asking_early_changes_neither_an_outage_nor_who_is_asked(tmp_path):
    async def body(_rt, client):
        client.addressee_enabled = True
        judge = client.addressee_judge = Judge(TimeoutError(), "other")
        await say(client, "i1", draft="你今天心情咋样", final="你今天心情咋样？")
        await until(lambda: kinds(client, "turn.started"))  # an outage never silences her
        assert kinds(client, "addressee.decided")[-1]["error"] == "TimeoutError"
        client._finish("completed")
        for item, draft, invalid in (("i2", "小安妮在吗", False),  # called by name: no question at all
                                     ("i3", "", False), ("i4", "咳咳", True)):
            await say(client, item, draft=draft, invalid=invalid)
        await asyncio.sleep(.02)
        assert len(judge.asked) == 1 and client._early_judge is None
    live(tmp_path, body)


def test_without_a_wake_word_a_dropped_line_opens_no_turn(tmp_path):
    """12-03: 42 of 195 did, and 19 of those waited a minute for a reply that never came."""
    async def body(_rt, client):
        client.addressee_enabled = True
        judge = client.addressee_judge = Judge()
        client._last_reply_t = time.monotonic() - 3  # not even right after her answer
        await say(client, "n1", draft="明天也是", final="明天也是很关键啊。", invalid=True)
        await asyncio.sleep(.02)
        assert client.turn_id is None and judge.asked == [] and not kinds(client, "turn.started")
        assert kinds(client, "transcript.ambient")[-1]["reason"] == "turn_invalid"
        # It is over: what is said in the background after it has no speech_started of its own.
        await client.handle({"type": "conversation.item.ambient_audio_transcription.completed",
                             "item_id": "a1", "transcript": "下周就要演示了。"}, client.robot.generation)
        assert kinds(client, "transcript.ambient")[-1]["text"] == "下周就要演示了。"
        # A call by name is still answered, as with the wake word.
        await say(client, "n2", draft="小安妮你明天在吗", final="小安妮，你明天在吗？", invalid=True)
        await until(lambda: sent(client, "response.create"))
        assert client.turn_id
    live(tmp_path, body)


def test_a_dropped_line_is_on_the_big_screen_once():
    shown = [build_display_message(kind, {"ts_ms": 1, "text": "明天也是很关键啊。", "item_id": "n1",
                                          "reason": reason}, "annie-a", "roomv2")
             for kind, reason in (("transcript.dropped", "turn_invalid"),
                                  ("transcript.ambient", "turn_invalid"),
                                  ("transcript.ambient", "ambient_audio"))]
    assert [bool(message) for message in shown] == [True, False, True]


def test_the_judge_does_not_think_aloud_and_keeps_its_connection():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"to":"robot"}'}}]})

    async def run():
        for model in ("deepseek-v4.1-flash-1214", "qwen-flash"):
            http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            assert (await AddresseeJudge("key", model=model, client=http).judge("s", "{}"))[0] == "robot"
            await http.aclose()
    asyncio.run(run())
    assert [body.get("enable_thinking") for body in bodies] == [False, None]
