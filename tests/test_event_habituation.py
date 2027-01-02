"""Habituation (11-19): the same poke again soon gets a few words, then only a small motion.

11-16 16:20-16:26: fifteen approaches in six minutes got fifteen quips.
"""

import asyncio
from types import SimpleNamespace

from annie_brain.event_policy import BRIEF_AGAIN, EventPolicy
from annie_core import NormalizedEvent
from annie_runtime.events import EventService
from annie_runtime.motions import InteractionMotions

NOW = 1_000_000


def router(policy):
    def route(kind, payload, at):
        return policy.route(NormalizedEvent(kind, payload), robot_id="a",
                            transport="verified:a", identity={}, now_ms=NOW + at)
    return route


def test_the_same_spot_touched_again_soon_fades_to_a_motion():
    route = router(EventPolicy(habituation=True))
    first = route("sensor.touch", {"id": 4, "name": "肩膀拍打", "level": 1}, 0)
    assert first["decision"] == "need_response" and BRIEF_AGAIN not in first["prompt"]
    second = route("sensor.touch", {"id": 4, "level": 1}, 4_000)
    assert second["decision"] == "need_response" and second["prompt"].endswith(BRIEF_AGAIN)
    third = route("sensor.touch", {"id": 4, "level": 1}, 8_000)
    assert (third["decision"], third["reason"], third["prompt"], third["stimulus"]) == (
        "habituated", "habituated", None, "body")
    other = route("sensor.touch", {"id": 1, "name": "额头", "level": 1}, 9_000)
    assert other["decision"] == "need_response" and BRIEF_AGAIN not in other["prompt"]
    hard = route("sensor.touch", {"id": 4, "level": 5}, 12_000)
    assert hard["decision"] == "need_response" and hard["prompt"].endswith(BRIEF_AGAIN)
    assert route("sensor.touch", {"id": 4, "level": 1}, 16_000)["decision"] == "habituated"
    rested = route("sensor.touch", {"id": 4, "level": 1}, 16_000 + 120_000)
    assert rested["decision"] == "need_response" and BRIEF_AGAIN not in rested["prompt"]


def test_someone_staying_close_is_remarked_on_twice_then_only_seen():
    route = router(EventPolicy(habituation=True))
    packet = {"id": 5, "name": "距离过近"}
    replies = [route("sensor.radar", packet, at) for at in range(0, 6 * 20_000, 20_000)]
    assert [row["decision"] for row in replies] == [
        "need_response", "need_response", "habituated", "habituated", "habituated", "habituated"]
    assert replies[1]["prompt"].endswith(BRIEF_AGAIN) and replies[2]["stimulus"] == "radar"
    assert route("sensor.radar", packet, 100_000 + 5_000)["reason"] == "cooldown"
    assert route("sensor.radar", packet, 100_000 + 121_000)["decision"] == "need_response"


def test_a_lingering_smell_also_fades_and_without_the_option_nothing_changes():
    route = router(EventPolicy(habituation=True))
    assert [route("sensor.gas", {"level": 1}, at)["decision"] for at in (0, 11_000, 22_000)] == [
        "need_response", "need_response", "habituated"]
    plain = router(EventPolicy())
    assert [plain("sensor.touch", {"id": 4, "level": 1}, at)["decision"]
            for at in (0, 4_000, 8_000, 12_000)] == ["need_response"] * 4


def test_touches_all_over_within_a_minute_ask_her_to_answer_the_run():
    route = router(EventPolicy(habituation=True))
    shoulder = route("sensor.touch", {"id": 4, "level": 1}, 0)
    again = route("sensor.touch", {"id": 4, "level": 1}, 9_000)
    forehead = route("sensor.touch", {"id": 1, "level": 1}, 15_000)
    cheek = route("sensor.touch", {"id": 3, "level": 1}, 34_000)
    assert "这一分钟里" not in shoulder["prompt"] and "这一分钟里" not in again["prompt"]
    assert again["prompt"].endswith(BRIEF_AGAIN)
    assert "被碰了3次（肩膀、额头）" in forehead["prompt"] and "别再猜TA想干什么" in forehead["prompt"]
    assert "被碰了4次（肩膀、额头、脸颊）" in cheek["prompt"]
    nose = route("sensor.touch", {"id": 2, "level": 1}, 34_000 + 61_000)
    assert "这一分钟里" not in nose["prompt"]
    off = router(EventPolicy())
    for at, spot in ((0, 4), (5_000, 1), (9_000, 3)):
        assert "这一分钟里" not in (off("sensor.touch", {"id": spot, "level": 1}, at)["prompt"] or "")


class Client:
    def __init__(self):
        self.published = []

    def publish(self, kind, **fields):
        self.published.append((kind, fields))


class Motions:
    def __init__(self):
        self.calls = []

    def react_quietly(self, robot_id, client, stimulus):
        self.calls.append((robot_id, stimulus))
        return "shy"


def test_a_habituated_event_is_answered_with_a_motion_not_a_turn():
    identity = {"chat_id": "c", "persona_id": "annie", "session_epoch": 1, "generation": 1}
    inner = SimpleNamespace(seen=[], on_event=lambda robot_id, event: inner.seen.append(event.kind))
    rt = SimpleNamespace(robots={"a": SimpleNamespace(session_state=lambda: dict(identity))},
                         realtime={"a": Client()}, started=False, motions=Motions(),
                         inner_life=inner)
    service = EventService(rt, habituation=True)
    for _ in range(3):
        row = service.route("a", NormalizedEvent("sensor.touch", {"id": 4, "level": 1},
                                                 ts_ms=None), "verified:a")
        service.policies["a"].held.clear()
    assert row["decision"] == "habituated" and row["motion"] == "shy"
    assert rt.motions.calls == [("a", "body")]
    assert inner.seen == ["sensor.touch"] * 3
    assert not service.pending["a"]


def test_changing_visitors_resets_personal_repetition_but_not_physical_signals():
    client = Client()
    client.company = lambda: (name, audience)
    chat, name, audience = "one", "阿梨", 1
    rt = SimpleNamespace(robots={"a": SimpleNamespace(session_state=lambda: {"chat_id": chat})},
                         realtime={"a": client}, started=False)
    service = EventService(rt, habituation=True)

    def route(level=1, kind="sensor.pressure"):
        return service.route("a", NormalizedEvent(kind, {"id": 4, "level": level}), "room")

    assert route()["decision"] == "need_response"
    route(0)
    assert route()["prompt"].endswith(BRIEF_AGAIN)
    assert route(kind="sensor.gas")["decision"] == "need_response"
    route(0, "sensor.gas")
    assert route(kind="sensor.radar")["decision"] == "need_response"
    name = None  # brief loss of recognition
    route(0)
    assert route()["decision"] == "habituated"
    name = "小周"
    assert route()["reason"] == "sensor_held"
    assert route(kind="sensor.radar")["reason"] == "cooldown"
    assert route(kind="sensor.gas")["prompt"].endswith(BRIEF_AGAIN)
    route(0)
    first = route()
    assert first["decision"] == "need_response"
    assert BRIEF_AGAIN not in first["prompt"] and "这一分钟里" not in first["prompt"]
    route(0)
    assert route()["prompt"].endswith(BRIEF_AGAIN)
    name, audience = None, 2
    route(0)
    assert BRIEF_AGAIN not in route()["prompt"]
    chat = "two"
    route(0)
    assert BRIEF_AGAIN not in route()["prompt"]


class Actions:
    enabled = True
    allowlist = ("shy", "fast_double_blink")
    catalog = {"shy": {"name": "害羞"}, "fast_double_blink": {"name": "连眨两下"}}

    def __init__(self):
        self.performed = []

    async def perform_now(self, robot_id, call_id, conversation_id, generation, script, **_):
        self.performed.append(script)
        return {"status": "published_unknown"}


def test_the_quiet_reaction_is_allowed_awake_spaced_and_never_over_her_voice():
    async def run():
        rt = SimpleNamespace(robots={"a": None}, actions=Actions())
        motions = InteractionMotions(rt)
        client = SimpleNamespace(wake=None, social_state={}, speech=None,
                                 robot=SimpleNamespace(generation=1))
        assert motions.react_quietly("a", client, "body") in Actions.allowlist
        assert motions.react_quietly("a", client, "body") is None
        motions.last_quiet["a"] -= 10
        assert motions.react_quietly("a", client, "radar") == "fast_double_blink"
        motions.last_quiet["a"] -= 10
        client.speech = SimpleNamespace(turn_id="t1")
        assert motions.react_quietly("a", client, "body") is None
        client.speech, client.wake = None, SimpleNamespace(state="SLEEP")
        assert motions.react_quietly("a", client, "body") is None
        await asyncio.gather(*motions.tasks)
        assert len(rt.actions.performed) == 2 and motions.stats["a"]["quiet"] == 2
    asyncio.run(run())
