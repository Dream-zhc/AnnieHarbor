"""An isolated HarborRuntime, no real hardware, provider key or visitor logs."""

import asyncio
import importlib
import json
from pathlib import Path

import pytest
from annie_brain.dialogue_voice import SITUATED_TALK, situated_messages

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def trials():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(ROOT / "scripts"))
        lab = importlib.import_module("现场对话盲测")

        async def collect():
            return {case["key"]: await lab.replay(case) for case in lab.SCENES}
        return lab, asyncio.run(collect())


def test_normalized_stimuli_have_real_admission_and_output(trials):
    lab, scenes = trials
    assert len(scenes) == len(lab.SCENES) == 20
    assert sum(not s["silent"] for s in scenes.values()) == 16
    assert scenes["heavy"]["trace"][-1]["kind"] == "sensor.pressure"
    assert "用力" in scenes["heavy"]["actual"] and "吓" in scenes["heavy"]["hint"]
    assert "第二回" in scenes["nose"]["actual"]
    assert "3次" in scenes["burst"]["actual"]
    assert scenes["burst"]["trace"][-1]["kind"] == "sensor.touch"
    assert scenes["smell"]["trace"][-1]["kind"] == "sensor.gas"
    assert scenes["radar"]["trace"][-1]["kind"] == "sensor.radar"
    assert scenes["waiting"]["trace"][-1]["waited"]
    for s in scenes.values():
        if s["external"] and not s["silent"]:
            assert s["trace"][-1]["requests"] == 1 and "非用户发言" in s["actual"]


@pytest.mark.parametrize(("name", "reason"), [
    ("held", "sensor_held"), ("release", "context_only"), ("third", "habituated"),
    ("cooldown", "cooldown"),
])
def test_silence_never_becomes_a_question(trials, name, reason):
    lab, events = trials
    event = events[name]
    assert event["trace"][-1]["reason"] == reason
    assert event["trace"][-1]["requests"] == 0
    assert not event["actual"]
    with pytest.raises(ValueError, match="未获准"):
        lab.messages("Q1", event, "机灵")
    assert "replies" not in asyncio.run(lab.Run.panel(None, event, 0))


def test_judge_is_not_in_generation_and_variants_share_evidence(trials):
    lab, scenes = trials
    for event in scenes.values():
        if event["silent"]:
            continue
        requests = {arm: lab.messages(arm, event, "机灵") for arm in lab.ARMS}
        assert requests["Q1"] == requests["Q2"] == requests["D1"] == requests["R1"]
        for arm, messages in requests.items():
            prompt = json.dumps(messages, ensure_ascii=False)
            assert event["focus"] not in prompt
            assert messages[0]["role"] == "system"
            assert messages[-1]["role"] == "user"
            assert (SITUATED_TALK in messages[0]["content"]) == (arm not in ("Q0", "R0"))
            if not event["external"]:
                assert messages[-1]["content"] == event["current"]
            if event["change"]:
                assert "学陶艺" not in prompt
        assert not set(lab.to_judge(event)).intersection({"model", "first_ms", "total_ms", "instructions"})
    assert "值夜班" in scenes["habit"]["hint"] and "守塔" in scenes["habit"]["hint"]
    assert "咖啡豆" in scenes["smell"]["visual"]
    assert "小周" in scenes["who"]["visual"] and "小吴" in scenes["who"]["visual"]


def test_private_hint_never_crosses_a_handover():
    messages = situated_messages("机灵", "我们见过吗", [("我在搬家", "保密")],
                                 new_visitor=True, inner="秘密是陶艺", visual="小周")
    assert len(messages) == 2 and "小周" in str(messages)
    assert "陶艺" not in str(messages) and "搬家" not in str(messages)
