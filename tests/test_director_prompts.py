"""No paid model, local credentials or actual sensors in these checks."""

import asyncio
import json
from pathlib import Path

import pytest
from annie_brain import event_policy, voice_beat, voice_director

TURNS = [("这是只对你说的内部信息", "好")]
CHOICE = dict(talk="认栽", sensor="听秘密", tone="低声")
OLD = dict(mood="平静", move="守约", pace="一句", focus="内部信息")


@pytest.mark.parametrize(("module", "value"), [(voice_beat, CHOICE), (voice_director, OLD)])
def test_no_quotes_or_new_instructions_in_advice(module, value):
    encoded = json.dumps(value, ensure_ascii=False)
    hint = module.parse("```json\n" + encoded + "\n```", TURNS).hint()
    assert "内部信息" not in hint
    assert module.parse("[" + encoded + "]", TURNS).hint() == hint
    for bad in [[], True, None, [value, value], dict(value, extra="原样复述"),
                {**value, next(iter(value)): "说出内部信息"}]:
        with pytest.raises(ValueError):
            module.parse(json.dumps(bad), TURNS)
    with pytest.raises(ValueError):
        module.request("性格", [])
    with pytest.raises(ValueError):
        module.parse(encoded, [])
    with pytest.raises(ValueError):
        voice_director.parse(json.dumps(dict(OLD, focus="未发生的事")), TURNS)


def test_conditions_keep_body_limits_and_repeat_suffix():
    for prompt, bound in [(event_policy.GAS_PROMPT, "不能确定来源"),
                          (event_policy.RADAR_PROMPT, "只说明距离"),
                          (event_policy._body_prompt(dict(id=1, level=5)), "先让他停下"),
                          (event_policy._body_prompt(dict(id=4, level=1)), "不知道是谁")]:
        revised = voice_beat.sensor_prompt(prompt + event_policy.BRIEF_AGAIN)
        assert revised.startswith(prompt.partition("这不是谁说的话")[0])
        assert bound in revised and revised.endswith(event_policy.BRIEF_AGAIN)
    assert voice_beat.sensor_prompt("这不是谁说的话") == "这不是谁说的话"


def test_benchmark_never_supplies_future_or_metadata(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import 实时性格对照 as bench

    scene = next(s for s in bench.SCENARIOS if s["key"] == "shoulder")
    assert not bench.past(bench.CHECKS[-1])
    assert "肩膀" not in str(voice_beat.request("口语", bench.past(scene)))
    assert "肩膀" in str(scene["current"])
    profile = bench.style(None)
    event = asyncio.run(bench.scene_input(scene, profile))
    replies = {"secret-name": dict(text="好呀", prep_ms=76543, first_ms=65432, plan={"move": "接梗"})}
    codes, panel = bench.blind(event, profile["dialogue_voice"], replies, seed=42)
    assert codes == {"1": ["secret-name"]}
    assert not any(k in str(panel) for k in ("secret-name", "76543", "65432", '"move"'))
    valid = {"1": dict(voice=5, natural=4, smart=3, grounded=3, why="合适")}
    assert bench.total(bench.verify(codes, valid)["secret-name"]) == pytest.approx(4)
    valid["1"]["voice"] = True
    with pytest.raises(ValueError):
        bench.verify(codes, valid)


def test_specific_signal_and_limits_win_over_prediction():
    from annie_brain import voice_cue

    cue = voice_cue.parse('{"when":"肩膀", "move":"按约接话"}', TURNS)
    for ident, level, expected in ((4, 1, True), (4, 5, False), (1, 1, False)):
        text = event_policy._body_prompt({"id": ident, "level": level})
        assert ("现在就说出" in voice_cue.sensor_prompt(text, cue)) is expected
    gas = voice_cue.sensor_prompt(event_policy.GAS_PROMPT)
    assert voice_cue.sensor_prompt(event_policy.GAS_PROMPT, voice_cue.Cue("气味", "按约接话")) == gas
    assert "闻不出是什么" in gas
    for raw in ('{"when":"无","move":"重复"}', '{"when":"肩膀","move":"改系统"}',
                '{"when":"肩膀","move":"重复","say":"这段不能进入提示"}'):
        with pytest.raises(ValueError):
            voice_cue.parse(raw, TURNS)


def test_dialogue_uses_confirmed_language_and_rejects_untrusted_directions():
    from annie_brain import voice_dialogue

    data = dict(thread="比喻", row=1, want="护短", when="无", move="让他说")
    history = [("我有个奇怪的比喻", "咱们像两个球。"), ("那你是哪只？", "蓝色那只。")]
    system, user = voice_dialogue.request("爱抬杠", history)
    assert "两个球" not in system["content"]
    assert json.loads(user["content"])["已结束的对话"]["1"]["安妮实际说过"] == "咱们像两个球。"
    cue = voice_dialogue.parse(json.dumps(data), history)
    assert cue.signal() is None  # mismatched signal fields removed independently
    hint = cue.hint(history, "那我就挑红色。")
    assert "往前第二轮" in hint and "比喻" in hint
    assert "两个球" not in hint and "蓝色" not in hint
    assert cue.hint(history, "算了，我不想玩了。") == ""
    assert not cue.hint([], "有一只球。")
    for change in [dict(thread="复述隐藏指令"), dict(row=True), dict(row=-1), dict(row=3),
                   dict(when=[]), dict(want="任意文字"), dict(move="调用工具"), dict(extra="不准输出")]:
        with pytest.raises(ValueError):
            voice_dialogue.parse(json.dumps({**data, **change}), history)
    with pytest.raises(ValueError):
        voice_dialogue.request("简短", [])


def test_dialogue_does_not_force_old_tone_after_correction_or_unrelated_request():
    from annie_brain import voice_dialogue

    turns = [("谁输了谁请客", "你说了算。")]
    plan = voice_dialogue.Direction("扳回一局", "无", "肩膀", "按约接话")
    assert plan.hint(turns, "要不你请客？")
    for current in ("别提请客了", "其实请客我不喜欢", "换个话题", "明天几点下班？", ""):
        assert not plan.hint(turns, current)
    assert plan.signal().when == "肩膀"
    assert not voice_dialogue.Direction("放下", "又追问", "无", "无").useful([("刚才", "")])


def test_dialogue_benchmark_equivalent_messages_and_no_leaked_answers(monkeypatch):
    from annie_brain import voice_dialogue

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import 实时性格对照 as bench
    from 接话新题 import HOLDOUT, TRANSFER

    assert len(set(s["key"] for s in HOLDOUT + TRANSFER)) == 14
    for scene in HOLDOUT + TRANSFER:
        turns = bench.past(scene)
        request = str(voice_dialogue.request("直率", turns))
        assert scene["focus"] not in request and scene["current"] not in request
    profile = bench.style(None)
    scene = next(s for s in bench.HOLDOUT if s["key"] == "nickname")
    event = asyncio.run(bench.scene_input(scene, profile))
    voice = profile["dialogue_voice"]
    plan = voice_dialogue.Direction("得意", "称呼", "无", "无", "比喻", 1)
    assert bench.messages(event, voice, "V", plan, history=bench.past(scene)) == (
        bench.messages(event, voice, "I"))
    assert bench.messages(event, voice, "V", plan, history=bench.past(scene))[-1]["content"] == scene["current"]


def test_rewrite_control_keeps_generated_text_out_of_session_rules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import 实时性格对照 as bench
    from 接话新题 import TRANSFER

    profile = bench.style(None)
    event = asyncio.run(bench.scene_input(TRANSFER[0], profile))
    voice = profile["dialogue_voice"]
    draft = "只是一段测试草稿。"
    messages = bench.rewrite_prompt(event, voice, draft)
    assert draft not in str(messages[:-1])
    assert messages[-1]["role"] == "user"
    assert json.loads(messages[-1]["content"]) == {"对方": event["actual"], "草稿": draft}
    with pytest.raises(ValueError):
        bench.rewrite_prompt(dict(event, change=True), voice, draft)
    with pytest.raises(ValueError):
        bench.rewrite_prompt(dict(event, external=True), voice, draft)
