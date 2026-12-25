"""12-24 review against the original Alice: what must not make her sulk, go silent, or resend her prompt."""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from annie_adapters import RuntimeStore
from annie_brain.alice_aliveness import (
    BEIJING,
    MIN_MS,
    PaletteMood,
    detect_turn_tone_signals,
    is_palette_hurt_here,
    update_palette_mood,
)
from annie_core import NormalizedEvent
from annie_runtime.inner_life import InnerLifeService

MORNING = int(datetime(2026, 12, 24, 10, 0, tzinfo=BEIJING).timestamp() * 1000)
HURT = "刚被对方嫌烦"


@pytest.mark.parametrize("text", [
    # Recorded lines a bare word search took for “shut up”.
    "没让你退下。", "你退下了吗？", "啊，小安妮。你让他闭嘴，他就直接待机。", "然后你让他闭嘴，他就直接就退下了。",
    "那个是咱刚才说话太多了。哦。我是看你手上那个麦克风。嗯。", "直接用退下退下闭嘴。",
    "嗯。这个最好是闭嘴，万一他那个中间他有环境去。好，你退",
    # Words that only look like an insult.
    "我爸有病住院了", "你看垃圾桶在哪", "废物利用怎么做", "外面吵死了怎么办", "你个小傻瓜", "他是不是傻子",
])
def test_words_not_aimed_at_her_do_not_hurt(text):
    signals = detect_turn_tone_signals(text)
    assert (signals.stop, signals.hush, signals.tone) == (False, False, "neutral")


@pytest.mark.parametrize("text", [
    "你他妈闭嘴。", "喂，闭嘴。", "你先闭嘴吧，不想听你说话了，退下吧。", "小安妮，你傻逼吗？", "问你，你是傻子吗？当时那么早。",
    "别说了，话真多，闭嘴吧", "你话真多", "你怎么这么笨死了", "滚开", "别烦我", "你真烦人",
])
def test_words_aimed_at_her_still_do(text):
    assert detect_turn_tone_signals(text).tone == "hostile"


def test_a_few_ordinary_exchanges_thaw_her():
    state = update_palette_mood(PaletteMood(), "@张三", MORNING, signals=detect_turn_tone_signals("你傻逼吗"))
    turns = 0
    while is_palette_hurt_here(state, "@张三", MORNING + turns * 20_000):
        turns += 1
        state = update_palette_mood(state, "@张三", MORNING + turns * 20_000,
                                    signals=detect_turn_tone_signals("今天天气怎么样"))
    assert 3 <= turns <= 6


class Client:
    def __init__(self):
        self.who, self.choice, self.resent, self.ready = None, "neutral", 0, False
        self.persona_snapshot = {"style_id": "annie"}
        self.speakers = SimpleNamespace(
            public=lambda: {"status": "matched", "name": self.who} if self.who else {"status": "unknown"})

    def active_persona_profile(self):
        return {"label": "机灵", "self": ""}

    def inner_changed(self):
        self.resent += 1

    def publish(self, _kind, **_fields):
        pass

    async def ask_decision(self, _state, _questions):
        return {"mood": {"choice": self.choice, "confidence": 0.9}}, "d3-test"


class Reflecting:
    model = "test"

    async def close(self):
        pass

    async def complete(self, system, _user, *, max_tokens=200):
        if "主观小日记" in system:
            return json.dumps({"entries": [], "self": [], "mood": {
                "word": "心疼", "why": "TA今天被裁员了", "level": 1}}, ensure_ascii=False)
        return "{}"


def drive(tmp_path, scenario, *, view=None, alice=None):
    async def run():
        store = RuntimeStore(tmp_path / "rt.db")
        store.migrate()
        clock, client = {"now": MORNING}, Client()
        monitor = SimpleNamespace(people_view=lambda: view)
        runtime = SimpleNamespace(
            store=store, robots={"a": SimpleNamespace(chat_id="booth", persona_id="annie")},
            realtime={"a": client}, room_monitors={"a": monitor} if view is not None else {})
        service = InnerLifeService(runtime, alice_chat=alice, clock=lambda: clock["now"])
        await service.start()

        async def say(text, reply="嗯"):
            clock["now"] += 20_000
            service.on_turn("a", chat_id="booth", user_text=text, reply_text=reply,
                            input_mode="audio", client=client)
            while service.tasks:
                await asyncio.gather(*list(service.tasks), return_exceptions=True)
        try:
            await scenario(service, clock, client, say)
        finally:
            await service.close()

    asyncio.run(run())


def test_someone_confiding_is_not_answered_coldly(tmp_path):
    async def scenario(service, _clock, client, say):
        client.choice = "worried"
        for text in ("我今天被裁员了", "干了五年，说走就走", "不知道怎么跟我妈说", "就想找个人说说话"):
            await say(text)
        assert HURT not in service.hint("a")

    drive(tmp_path, scenario, alice=Reflecting())


def test_a_strangers_insult_is_not_held_against_the_next_person(tmp_path):
    async def scenario(service, clock, client, say):
        await say("小安妮，你傻逼吗？")
        assert HURT in service.hint("a")
        clock["now"] += 2 * MIN_MS
        client.who = "李四"
        service.on_event("a", NormalizedEvent(kind="vision.known_arrival", source="v", payload={"name": "李四"}))
        assert HURT not in service.hint("a") and "对方嫌烦" not in service.hint("a")
        client.who = None
        clock["now"] += 4 * MIN_MS  # another unrecognised visitor
        assert HURT not in service.hint("a")

    drive(tmp_path, scenario)


def test_someone_she_knows_is_remembered_for_it(tmp_path):
    async def scenario(service, clock, client, say):
        client.who = "张三"
        await say("你他妈闭嘴。")
        clock["now"] += 20 * MIN_MS
        assert HURT in service.hint("a")
        service.on_person_forgotten("a", "张三")
        assert "张三" not in service.hint("a")

    drive(tmp_path, scenario)


def test_standby_words_are_obeyed_not_resented(tmp_path):
    async def scenario(service, _clock, _client, say):
        await say("小安妮，你先别说话了。", "好，我歇着")
        assert HURT not in service.hint("a")

    drive(tmp_path, scenario)


def test_an_idle_hour_does_not_keep_resending_the_prompt(tmp_path):
    async def scenario(service, clock, client, say):
        for text in ("你好", "介绍一下你自己", "北京天气怎么样"):
            await say(text)
        before = client.resent
        for _ in range(360):
            clock["now"] += 10_000
            service._notify("a")
        assert client.resent - before <= 8

    drive(tmp_path, scenario)


def test_remarks_nobody_answered_do_not_silence_her_for_the_next_visitor(tmp_path):
    view = {"count": 1, "names": [], "gaze_name": None}

    async def scenario(service, clock, _client, _say):
        service.unanswered_proactive["a"] = 3
        service._consider_thoughts("a", clock["now"])
        clock["now"] += 5 * MIN_MS
        service._consider_thoughts("a", clock["now"])
        assert service.unanswered_proactive["a"] == 3  # the same person is still there
        view["count"] = 0
        for _ in range(7):
            clock["now"] += 10_000
            service._consider_thoughts("a", clock["now"])
        assert service.unanswered_proactive["a"] == 0

    drive(tmp_path, scenario, view=view)
