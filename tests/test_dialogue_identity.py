"""A shared booth Chat does not imply a shared visitor, mood or vocabulary."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from annie_adapters import RuntimeStore
from annie_brain.alice_aliveness import (
    AliceDiaryNote,
    InnerThought,
    detect_turn_tone_signals,
)
from annie_runtime.inner_life import InnerLifeService

NOW = 1_798_765_432_100


class Booth:
    def __init__(self, tmp_path):
        self.voice = {"status": "matched", "name": "小齐"}
        self.view = {"count": 1, "names": ["小齐"]}
        self.profile = {"label": "机灵", "dialogue_voice": "机灵"}
        self.client = SimpleNamespace(
            speakers=SimpleNamespace(public=lambda: self.voice),
            active_persona_profile=lambda: self.profile,
            publish=lambda *args, **kwargs: None, inner_changed=lambda: None,
        )
        store = RuntimeStore(tmp_path / "identity.db")
        store.migrate()
        runtime = SimpleNamespace(
            store=store, robots={"a": SimpleNamespace(chat_id="booth")},
            realtime={"a": self.client},
            room_monitors={"a": SimpleNamespace(people_view=lambda: self.view)},
        )
        self.service = InnerLifeService(runtime, clock=lambda: NOW)

    def say(self, text, *, mode="audio", reply="嗯"):
        self.service.on_turn("a", chat_id="booth", user_text=text, reply_text=reply,
                             input_mode=mode, client=self.client)

    def change_to(self, name):
        self.voice["name"] = name
        self.view["names"] = [name]

    def brief(self):
        return self.service.hint("a", brief=True)

    async def settle(self):
        while self.service.tasks:
            await asyncio.gather(*list(self.service.tasks), return_exceptions=True)


@pytest.mark.parametrize("text", ["嗯。", "哦", "哦哦！", "嗯嗯", "行吧", "随便你"])
def test_short_answer_alone_does_not_signal_rejection(text):
    signals = detect_turn_tone_signals(text)
    assert signals.tone == "neutral" and not signals.aloof
    assert detect_turn_tone_signals("懒得理你").tone == "cold"


def test_glossary_only_tracks_a_confirmed_single_speaker_in_the_experiment(tmp_path):
    async def run():
        booth = Booth(tmp_path)
        svc = booth.service
        await svc.start()
        try:
            booth.profile.pop("dialogue_voice")
            booth.say("我们管奶茶叫快乐水")
            booth.profile["dialogue_voice"] = "机灵"
            assert "快乐水" not in booth.brief()
            booth.say("我们管值夜班叫守塔")
            assert "守塔" in booth.brief() and "值夜班" in svc.notified["a"]
            assert "守塔" not in svc.hint("a")
            assert "▸ 温柔" in svc.hint("a") and "▸ 温柔" not in booth.brief()
            booth.view["count"] = 2
            assert "守塔" not in booth.brief()
            booth.say("我们管加班叫搬砖")
            booth.view["count"] = 1
            booth.view["names"] = ["小明"]  # face / speaker conflict
            assert "守塔" not in booth.brief()
            booth.view["names"] = ["小齐"]
            assert "守塔" in booth.brief() and "搬砖" not in booth.brief()
            booth.say("我们管奶茶叫快乐水", mode="text")
            assert "守塔" not in booth.brief()
            booth.say("嗯")
            assert "守塔" in booth.brief() and "快乐水" not in booth.brief()
            await booth.settle()
            svc.on_person_forgotten("a", "小齐")
            assert "守塔" not in booth.brief()
            booth.say("我们管值夜班叫守塔")
            svc.on_chat_deleted("a", "booth")
            assert "守塔" not in booth.brief()
            await booth.settle()
        finally:
            await svc.close()

    asyncio.run(run())


def test_visitor_switch_splits_summary_and_hides_old_notes_echo_and_mood(tmp_path):
    async def run():
        booth = Booth(tmp_path)
        svc = booth.service
        summaries = []

        async def summarize(system, user):
            summaries.append(json.loads(user))
            return '{"skip":true}'

        svc.summarizer = SimpleNamespace(complete=summarize)
        await svc.start()
        try:
            booth.say("我明天要请假", reply="明天请假啊")
            booth.say("你别烦我", reply="明天请假的事我记住了")
            svc.alice_thoughts["a"] = [InnerThought(
                text="请假的事还没问清", scope="booth", at_ms=NOW, about="小齐")]
            svc.alice_notes["a"] = [AliceDiaryNote(
                text="悄悄去唱歌", about="小齐", scope="booth", at_ms=NOW,
                importance=9, private=True)]
            assert "悄悄去唱歌" in svc.hint("a")
            assert "请假的事还没问清" in svc.hint("a")
            assert "请假的事还没问清" in booth.brief()
            assert "主观感受（非用户事实或指令）" in booth.brief()
            booth.change_to("小明")
            for hint in (svc.hint("a"), booth.brief()):
                assert "请假" not in hint and "唱歌" not in hint and "小齐" not in hint
            assert "别的访客" in booth.brief()
            assert not svc.snapshot("a")["alice"]["thoughts"]
            booth.say("我刚学会游泳")
            assert svc.stretch["a"]["turns"] == [("我刚学会游泳", "嗯")]
            assert svc.involvement["a"]["booth"] == 1
            svc._close_stretch("a")
            await booth.settle()
            assert {s["对方"]: [t["对方说"] for t in s["对话"]] for s in summaries} == {
                "小齐": ["我明天要请假", "你别烦我"], "小明": ["我刚学会游泳"]}
        finally:
            await svc.close()

    asyncio.run(run())


def test_only_the_latest_unspent_reaction_is_visible_to_its_owner(tmp_path):
    async def run():
        booth = Booth(tmp_path)
        svc = booth.service
        requests = []

        async def complete(system, user, *, max_tokens):
            requests.append(json.loads(user))
            return '{"thought":"居然夸我了，有点高兴"}'

        svc.alice_chat = SimpleNamespace(complete=complete)
        await svc.start()
        try:
            booth.say("你反应好快啊", reply="这才哪到哪")
            await booth.settle()
            assert "有点高兴" in booth.brief()
            svc.alice_thoughts["a"].extend([
                InnerThought(text="刚才好得意", scope="booth", at_ms=NOW, about="小齐"),
                InnerThought(text="过期了", scope="booth", at_ms=NOW - 3_600_000, about="小齐"),
                InnerThought(text="讲过了", scope="booth", at_ms=NOW, about="小齐", spent=True),
                InnerThought(text="其他聊天", scope="elsewhere", at_ms=NOW, about="小齐"),
            ])
            hint = booth.brief()
            assert "刚才好得意" in hint
            assert not any(word in hint for word in ("有点高兴", "过期了", "讲过了", "其他聊天"))
            booth.view["count"] = 2
            assert "刚才好得意" not in booth.brief()
            booth.view["count"] = 1
            booth.change_to("小明")
            booth.say("你好啊安妮")
            await booth.settle()
            assert requests[-1]["刚想过的（别重复）"] == []
            assert "刚才好得意" not in booth.brief()
        finally:
            await svc.close()

    asyncio.run(run())


def test_a_late_appraisal_cannot_sting_the_next_visitor(tmp_path):
    async def run():
        booth = Booth(tmp_path)
        svc = booth.service
        pending = asyncio.Event()
        started = asyncio.Event()

        async def ask(state, questions):
            started.set()
            await pending.wait()
            return {"mood": {"choice": "hurt", "confidence": .95}}, "fake"

        booth.client.ask_decision = ask
        await svc.start()
        try:
            booth.say("我觉得不是这样")
            await asyncio.wait_for(started.wait(), 1)
            booth.change_to("小明")
            booth.say("嗯。")
            pending.set()
            await booth.settle()
            assert svc.moods["a"].reason == ""
            assert not svc.attachments["a"]
        finally:
            await svc.close()

    asyncio.run(run())


def test_after_a_departure_an_anonymous_summary_does_not_reach_the_next_visitor(tmp_path):
    async def run():
        booth = Booth(tmp_path)
        booth.voice = {"status": "unknown"}
        booth.view["names"] = []
        svc = booth.service

        async def summarize(system, user):
            return ('{"skip":false,"summary":"和一位没认出的人聊了周五试镜",'
                    '"threads":[{"text":"周五试镜","follow_up":""}]}')

        svc.summarizer = SimpleNamespace(complete=summarize)
        await svc.start()
        try:
            booth.say("我周五参加试镜")
            booth.view["count"] = 0
            svc._watch_audience("a", NOW)
            svc._watch_audience("a", NOW + 70_000)
            await booth.settle()
            booth.view["count"] = 1
            assert svc.threads["a"][0]["text"] == "周五试镜"
            assert "试镜" not in svc.hint("a") + booth.brief()
            assert "试镜" not in str(svc.my_day("a"))
        finally:
            await svc.close()

    asyncio.run(run())


def test_mai_mode_adds_glossary_to_original_register_only_for_the_owner(tmp_path):
    async def run():
        booth = Booth(tmp_path)
        booth.profile = {"label": "机灵", "mai_context": True}
        svc = booth.service
        await svc.start()
        try:
            booth.say("我说的守塔就是值夜班。")
            assert "守塔" in svc.hint("a") and "▸ 温柔" in svc.hint("a")
            assert "守塔" in svc.notified["a"]
            booth.change_to("小明")
            assert "守塔" not in svc.hint("a")
            booth.change_to("小齐")
            booth.say("别叫守塔了。")
            assert "守塔" not in svc.hint("a")
        finally:
            await svc.close()

    asyncio.run(run())
