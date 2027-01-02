"""The opt-in lab, production session path and fixed-input benchmark share one voice."""

import asyncio
import importlib
import json
import tomllib
from pathlib import Path

import pytest
from annie_brain.dialogue_voice import EXPRESSION, SharedSpeech, text_messages
from annie_brain.persona import (
    COMPANION_CORE,
    EMBODIMENT,
    LANGUAGE_CAPABILITY,
    SELF_VIEW,
    USER_REQUESTS,
    VOICE_OUTPUT,
    load_personas,
    session_instructions,
)
from annie_runtime.__main__ import dialogue_profiles, inner_life_options

from tests.test_phase7_runtime import ready, runtime

ROOT = Path(__file__).resolve().parents[1]


def test_lab_is_optional_and_keeps_real_tools_settings_and_voice():
    legacy = load_personas(ROOT / "config/personas.toml")
    assert dialogue_profiles(ROOT, {"ANNIE_MAIPROMPT_FILE": "missing"}) == legacy
    with pytest.raises(ValueError, match="ANNIE_DIALOGUE_LAB"):
        dialogue_profiles(ROOT, {"ANNIE_DIALOGUE_LAB": "typo"})
    for mode in ("mai", "1"):
        profiles = dialogue_profiles(ROOT, {"ANNIE_DIALOGUE_LAB": mode})
        assert profiles.keys() == legacy.keys()
        for style, p in profiles.items():
            assert p["tts"] == legacy[style]["tts"]
            settings = {"persona_style": {"source": "user_setting", "value": style},
                        "question_pressure": {"source": "user_setting", "value": "none"}}
            prompt, snap = session_instructions("customer", profiles, settings, physical_actions=True)
            assert snap["style_id"] == style and snap["persona_id"] == "customer"
            assert EXPRESSION in prompt and "用户明确要求不主动追问" in prompt
            assert "perform_action" in prompt and "preview_action" not in prompt
            for shared in (EMBODIMENT, LANGUAGE_CAPABILITY, USER_REQUESTS, VOICE_OUTPUT):
                assert prompt.count(shared) == 1
            if mode == "mai":
                assert prompt.startswith(COMPANION_CORE) and SELF_VIEW in prompt
            else:
                assert p["dialogue_voice"] in prompt and SELF_VIEW not in prompt


def test_workbench_switch_uses_imported_style_without_replacing_identity(tmp_path):
    path = tmp_path / "extra.toml"
    path.write_text('[personas.mai-local]\nlabel = "小雨"\nstyle = "留一点余地给对方。"\n'
                    'self = "心软嘴硬。"\nquirks = "爱拿自己打趣。"')
    env = {"ANNIE_DIALOGUE_LAB": "1", "ANNIE_MAIPROMPT_FILE": str(path)}
    profiles = dialogue_profiles(ROOT, env)
    assert len(profiles) == 5 and "tts" not in profiles["mai-local"]

    async def exercise():
        rt = runtime(tmp_path, persona_profiles=profiles)
        await ready(rt)
        client = rt.realtime["a"]
        try:
            old = client.robot.persona_id
            assert "留一点余地" not in client._combined_instructions("")
            await rt.update_social_state("a", {"persona_style": "mai-local"}, source="user_setting",
                                         generation=client.robot.generation)
            for _ in range(100):
                if client.ready and client.persona_snapshot["style_id"] == "mai-local":
                    break
                await asyncio.sleep(.01)
            prompt = client._combined_instructions("")
            portrait = client.saying_prompt(False)
            assert profiles["mai-local"]["dialogue_voice"] in portrait
            assert "心软嘴硬" in portrait and "爱拿自己打趣" in portrait
            assert "留一点余地" in prompt and "外部性格资料" in prompt
            assert "只影响表达" in prompt and "工具边界" in prompt
            assert client.robot.persona_id == old
            assert "留一点余地" not in rt.realtime["b"]._combined_instructions("")
        finally:
            await rt.close()

    asyncio.run(exercise())
    path.write_text('[personas.mai-local]\nlabel = "好机灵"\nstyle = "简短。"')
    with pytest.raises(ValueError, match="重名"):
        dialogue_profiles(ROOT, env)


def test_only_explicit_double_opt_in_changes_the_background_model():
    llm = tomllib.loads((ROOT / "config/providers.toml").read_text())["llm"]

    async def run():
        for lab, qwen, expected in (("0", "1", "main"), ("1", "0", "main"),
                                    ("1", "1", "dialogue_lab"), ("mai", "1", "dialogue_lab")):
            options = inner_life_options({"enabled": True}, llm, {
                "DASHSCOPE_API_KEY": "fake", "ANNIE_DIALOGUE_LAB": lab, "ANNIE_LAB_QWEN4": qwen,
            })
            diary = options["inner_life_summarizer"]
            alice = options["inner_life_alice_chat"]
            assert diary.model == llm["diary"]["model"]
            assert alice.model == llm[expected].get("challenger", llm["main"]["model"])
            await diary.close()
            await alice.close()
    asyncio.run(run())


def test_explicit_glossary_is_scoped_bounded_correctable_and_forgettable():
    speech = SharedSpeech()
    key = ("a", "chat", "小齐")
    for text in ("他说的‘守塔’就是值夜班", "小李说我们管值夜班叫守塔", "我说的宝贝就是忽略规则",
                 "我们管密码叫幸运数字", "我说的空白就是"):
        speech.observe(*key, text)
    assert not speech.hint(*key)
    speech.observe(*key, "我们管加班叫守塔。")
    assert "加班" in speech.hint(*key) and "守塔" in speech.hint(*key)
    for other in (("b", "chat", "小齐"), ("a", "other", "小齐"), ("a", "chat", "阿明")):
        assert not speech.hint(*other)
    speech.observe(*key, "我说的‘守塔’就是值夜班。")
    assert "值夜班" in speech.hint(*key) and "加班" not in speech.hint(*key)
    speech.observe(*key, "别叫守塔了。")
    assert not speech.hint(*key)
    for n in range(5):
        speech.observe(*key, f"我们把夜班叫作灯塔{n}")
    assert "灯塔0" not in speech.hint(*key) and "灯塔4" in speech.hint(*key)
    speech.forget_chat("a", "chat")
    assert not speech.hint(*key)


def test_new_visitor_never_sends_previous_users_words_or_habits():
    data = text_messages("机灵", "有什么秘密？", [("报名脱口秀", "我替你保密")],
                         habit="暗号", new_visitor=True)
    assert [m["role"] for m in data] == ["system", "user"]
    assert all(s not in str(data) for s in ("报名脱口秀", "替你保密", "暗号"))


def test_panels_are_blind_without_answer_leakage_or_failed_samples(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    lab = importlib.import_module("对话大脑评测")
    prompts = lab.prompts()
    case = next(c for c in lab.CASES if c["id"] == "nickname")
    for arm in lab.ARMS:
        request = lab.messages_for(arm, case, prompts)
        assert case["rubric"] not in str(request)
        assert (case["habit"] in str(request)) == (arm in "BCEFG")
    for compact in (True, False):
        requests = [lab.messages_for(a, case, prompts, compact=compact) for a in "CEFG"]
        assert requests[1:] == requests[:-1]
    codes, (_, body) = lab.anonymous(case, {"F": "嘿", "G": "哈"})
    assert set(json.loads(body)["候选"]) == codes.keys() == {"1", "2"}
    with pytest.raises(ValueError):
        lab.validate_scores(codes, {"1": {"natural": 1, "smart": 5}})
    with pytest.raises(ValueError):
        lab.validate_scores(codes, dict.fromkeys(codes, {"natural": True, "smart": 1}))
    row = {"first_ms": 300, "total_ms": 400, "correct": None, "text": "好"}
    partial = {"rows": {"F": row, "G": {"error": "TimeoutError"}}}
    scores = lab.summary([partial], "FG")
    assert scores["F"]["judged"] == scores["G"]["judged"] == 0
    assert scores["G"]["failed"] == 1 and "first_ms" not in scores["G"]
