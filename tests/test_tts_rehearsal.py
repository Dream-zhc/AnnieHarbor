"""Her first sentence is synthesized before it is certain that she will say it (12-25)."""

import asyncio
import time

import annie_runtime.speech as speech_module
from annie_core.speech_style import SpeechStyle
from annie_runtime.speech import WARM_RENEW_SECONDS, SpeechOutput

from tests.test_phase4b import FakePublisher, FakeRobot, FakeTts

STYLE = SpeechStyle(instruction="声音明亮。", source="runtime_context")


def make_output(factory=FakeTts, style=STYLE):
    FakeTts.instances.clear()
    events = []
    output = SpeechOutput(FakeRobot(), FakePublisher(), url="wss://example.test/api-ws/v1/inference",
                          key="fake", voice="keep", socket_factory=factory, first_chars=2,
                          style_provider=lambda turn, identity: style,
                          event=lambda kind, **fields: events.append((kind, fields)))
    return output, events


def sent(action):
    return [m["payload"]["input"].get("text") if action == "continue-task" else m["header"]["task_id"]
            for tts in FakeTts.instances for m in tts.sent if m["header"]["action"] == action]


async def speak(output, turn, text):
    await output.feed(turn, output.robot.session_state(), text)
    await output.finish(turn)
    await asyncio.wait_for(output.worker, 3)


def test_the_rehearsed_opening_is_taken_up_and_nothing_is_said_twice():
    async def run():
        output, events = make_output()
        try:
            output.rehearse("哟，又挠了？", SpeechStyle(instruction="声音明亮。", source="runtime_default"), "keep")
            await asyncio.wait_for(output.rehearsal.ready.wait(), 1)
            await asyncio.sleep(.02)
            assert not output.publisher.messages and output.turn_id is None  # said to nobody
            await speak(output, "t1", "哟，又挠了？挠成啥样了？")
            assert len(sent("run-task")) == 1
            assert "".join(sent("continue-task")) == "哟，又挠了？挠成啥样了？"
            assert output.submitted_text == "哟，又挠了？挠成啥样了？"  # the aligner sees all of it
            assert [f["origin"] for k, f in events if k == "tts.connection"] == ["rehearsed"]
            assert output.rehearsal is None and output.error is None and output.samples
        finally:
            await output.close()
    asyncio.run(run())


def test_other_words_another_tone_or_voice_start_afresh():
    async def run():
        for text, style, voice in (("今天天气不错。", STYLE, "keep"),
                                   ("你好呀。", SpeechStyle(instruction="低落。"), "keep"),
                                   ("你好呀。", STYLE, "other")):
            output, events = make_output()
            try:
                output.rehearse(text, style, voice)
                await asyncio.wait_for(output.rehearsal.ready.wait(), 1)
                await speak(output, "t1", "你好呀。坐会儿？")
                assert len(sent("run-task")) == 2 and output.rehearsal is None
                own = next(tts for tts in FakeTts.instances
                           if tts.sent and tts.sent[0]["header"]["task_id"] == sent("run-task")[-1])
                assert "".join(m["payload"]["input"]["text"] for m in own.sent
                               if m["header"]["action"] == "continue-task") == "你好呀。坐会儿？"
                assert output.connect_stats["rehearsal_dropped"] == 1 and output.error is None
            finally:
                await output.close()
    asyncio.run(run())


def test_a_refused_rehearsal_costs_the_reply_nothing():
    class Refuses(FakeTts):
        async def send(self, message):
            if self is FakeTts.instances[0]:
                raise ConnectionError("closed by the provider")
            await super().send(message)

    async def run():
        output, _events = make_output(Refuses)
        try:
            output.rehearse("你好呀。", STYLE, "keep")
            await asyncio.wait_for(output.rehearsal.ready.wait(), 1)
            await speak(output, "t1", "你好呀。")
            assert output.error is None and output.submitted_text == "你好呀。" and output.samples
        finally:
            await output.close()
    asyncio.run(run())


def test_an_opening_nobody_takes_up_is_let_go(monkeypatch):
    monkeypatch.setattr(speech_module, "REHEARSAL_SECONDS", .02)

    async def run():
        output, _events = make_output()
        try:
            output.rehearse("你好呀。", STYLE, "keep")
            await asyncio.sleep(.1)
            assert output.rehearsal is None and output.connect_stats["rehearsal_dropped"] == 1
            assert any(tts.closed for tts in FakeTts.instances)
        finally:
            await output.close()
    asyncio.run(run())


def test_a_connection_about_to_expire_is_renewed_while_the_old_one_still_serves():
    async def run():
        output, _events = make_output()
        try:
            output.prewarm()
            await output._warm_task
            first = output._warm_socket
            output.prewarm()
            assert output._warm_socket is first and len(FakeTts.instances) == 1  # young enough
            output._warm_at = time.monotonic() - WARM_RENEW_SECONDS - 1
            output.prewarm()
            # A reply that starts right now does not wait for the new handshake.
            socket, origin, _ms = await output._acquire_socket("t1", output.robot.session_state())
            assert socket is first and origin == "prewarmed"
            await output._warm_task
            assert output._warm_socket is not first and len(FakeTts.instances) == 2
            await first.close()
        finally:
            await output.close()
    asyncio.run(run())
