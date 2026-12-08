"""She speaks from herself (user 12-07): identity, her own side of each style, her looks per robot."""

import pytest
from annie_brain import event_policy, inner_life, persona
from annie_runtime import validate_self_notes
from annie_runtime.realtime import MY_DAY_RULE, visual_instructions

from tests.test_wake_call_recovery import EchoSocket, HarborRuntime, RobotConfig

PROFILES = {"annie": {"label": "机灵", "style": "脑子快。", "quirks": "观点：猫派。", "self": "爱面子。"}}


def test_she_is_a_person_with_a_body_not_a_companion_product():
    assert "陪伴机器人" not in persona.COMPANION_CORE + persona.EMBODIMENT
    assert "说话从“我”出发" in persona.COMPANION_CORE
    assert "一听就是玩笑的话可以说" in persona.COMPANION_CORE
    for part in ("摄像头", "传感器", "舵机"):
        assert persona.EMBODIMENT.count(part) == 1  # named once, as words she does not use
    text, _ = persona.session_instructions("annie", PROFILES, {}, self_notes="今天戴着黑框眼镜。")
    order = [text.index(mark) for mark in ("脑子快。", "【机灵的观点和口头禅】", "【机灵的你自己】爱面子。",
                                           "【你的样子和东西】今天戴着黑框眼镜。", "【你是主角之一】",
                                           "【聊得有意思】", "【你的身体】")]
    assert order == sorted(order)
    assert text.count("【你的样子和东西】") == 1
    plain, _ = persona.session_instructions("annie", PROFILES, {})
    assert "【你的样子和东西】" not in plain and "【你是主角之一】" in plain
    bare, _ = persona.session_instructions("annie", {"annie": {"label": "机灵", "style": "脑子快。"}}, {})
    assert "的你自己】" not in bare


def test_a_style_may_say_what_she_cares_about_within_a_limit(tmp_path):
    path = tmp_path / "personas.toml"
    path.write_text('[personas.a]\nlabel = "机灵"\nstyle = "快"\nself = "爱面子"\n', encoding="utf-8")
    assert persona.load_personas(path)["a"]["self"] == "爱面子"
    path.write_text('[personas.a]\nlabel = "机灵"\nstyle = "快"\nself = "' + "长" * 241 + '"\n',
                    encoding="utf-8")
    with pytest.raises(ValueError):
        persona.load_personas(path)


def test_her_looks_are_per_robot_and_checked_at_start(tmp_path):
    robots = {"a": object()}
    assert validate_self_notes(None, robots) == {}
    assert validate_self_notes({"a": " 短发 "}, robots) == {"a": "短发"}
    assert validate_self_notes({"a": ""}, robots) == {}
    for bad in ({"b": "短发"}, {"a": "长" * 301}, {"a": 3}, ["短发"]):
        with pytest.raises(ValueError):
            validate_self_notes(bad, robots)

    def runtime(notes):
        return HarborRuntime([RobotConfig("a", room_id="roomv2")], tmp_path / "w.db",
                             realtime_key="fake", realtime_socket_factory=EchoSocket, self_notes=notes)

    assert runtime({"a": "短发"}).realtime["a"].self_notes == "短发"
    assert runtime(None).realtime["a"].self_notes == ""
    with pytest.raises(ValueError):
        runtime({"nobody": "短发"})


def test_events_are_things_that_happen_to_her_and_say_what_to_answer():
    prompts = (event_policy._body_prompt({"id": 1, "level": 1}), event_policy.GAS_PROMPT,
               event_policy.RADAR_PROMPT)
    for prompt in prompts:
        assert prompt.startswith("现场情况：") and "发生在你身上的事" in prompt
        assert "开口就冲着面前的人说" in prompt and "不执行物理动作" in prompt
        assert "被碰的是你本人" not in prompt and "不要用" not in prompt
    assert "第二回" in event_policy.BRIEF_AGAIN
    lunch = next(intent for _start, _end, key, intent in inner_life.MOMENTS if key == "lunch")
    assert "吃饭了没" not in lunch
    assert "先说你自己这边的事或感受" in inner_life.thought_prompt(lunch, mood="心情平静")


def test_her_view_and_her_day_have_their_own_rules():
    assert "换成你的视角" in visual_instructions("基础", "【眼前画面，1人】一位朋友。")
    assert "换成你的视角" not in visual_instructions("基础", "")
    assert "recall_my_day" in MY_DAY_RULE and "不为它查" in MY_DAY_RULE


def test_her_body_says_what_she_cannot_do_or_feel():
    body = persona.EMBODIMENT
    assert "没有手" in body and "抱不了人" in body and "不吃不喝" in body
    assert "分不出冷热软硬" in body and "心情和精神头是真的" in body
    assert "眼睛被挡了" in body and "被挡住的地方不说看到了什么" in body
    assert "不因此成了那儿的人" in body
    assert "独立个体" in persona.SELF_VIEW and "直接开口请人帮忙" in persona.SELF_VIEW
