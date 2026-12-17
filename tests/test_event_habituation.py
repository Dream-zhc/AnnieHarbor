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


class Actions:
    enabled = True
    allowlist = ("shy", "fast_double_blink")
    catalog = {"shy": {"name": "害羞"}, "fast_double_blink": {"name": "连眨两下"}}

    def allowed(self, _robot_id):
        return self.allowlist

    def catalog_for(self, _robot_id):
        return self.catalog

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


def test_expired_queued_events_do_not_consume_habituation_or_cooldown():
    async def run():
        identity = {"chat_id": "c", "persona_id": "annie", "session_epoch": 1, "generation": 1}
        submitted = []

        class BusyClient(Client):
            ready = True
            speech_active = True
            turn_id = None
            response_id = None
            speech = None
            _last_conversation_activity_t = 0.0

            async def submit_text(self, text, **_):
                submitted.append(text)
                return {"turn_id": f"t-{len(submitted)}"}

        coordinator = SimpleNamespace(
            event_block_reason=lambda *, model_busy, playback_active: (
                "model_busy" if model_busy else "playback_active" if playback_active else None
            ),
        )
        client = BusyClient()
        rt = SimpleNamespace(
            robots={"a": SimpleNamespace(session_state=lambda: dict(identity),
                                         coordinator=coordinator)},
            realtime={"a": client}, started=True,
        )
        service = EventService(rt, habituation=True, greet_cooldown_ms=30 * 60_000)
        try:
            # Two touches expire while the model is busy: neither spoke, so
            # neither should burn habituation toward silence.
            for _ in range(2):
                row = service.route("a", NormalizedEvent("sensor.pressure",
                                                         {"id": 1, "name": "额头", "level": 2},
                                                         ttl_ms=40), "verified:a")
                assert row["decision"] == "need_response"
                await asyncio.sleep(0.08)
                assert row["status"] == "expired"
                service.policies["a"].held.clear()
            client.speech_active = False
            fresh = service.route("a", NormalizedEvent("sensor.pressure",
                                                       {"id": 1, "name": "额头", "level": 2},
                                                       ttl_ms=5000), "verified:a")
            assert fresh["decision"] == "need_response" and BRIEF_AGAIN not in fresh["prompt"]
            for _ in range(50):
                if fresh["status"] == "submitted_unknown":
                    break
                await asyncio.sleep(0.01)
            assert fresh["status"] == "submitted_unknown" and len(submitted) == 1

            # An expired known-person greeting must not lock out the 30-min cooldown.
            client.speech_active = True
            missed = service.route("a", NormalizedEvent("vision.known_arrival",
                                                        {"id": "p1", "name": "张三"},
                                                        ttl_ms=40), "verified:a")
            assert missed["decision"] == "need_response"
            await asyncio.sleep(0.08)
            assert missed["status"] == "expired"
            client.speech_active = False
            again = service.route("a", NormalizedEvent("vision.known_arrival",
                                                       {"id": "p1", "name": "张三"},
                                                       ttl_ms=5000), "verified:a")
            assert again["decision"] == "need_response"
            for _ in range(50):
                if again["status"] == "submitted_unknown":
                    break
                await asyncio.sleep(0.01)
            assert again["status"] == "submitted_unknown" and len(submitted) == 2
        finally:
            await service.close()
    asyncio.run(run())


def test_playback_active_timer_unblocks_queued_touch_before_ttl():
    async def run():
        identity = {"chat_id": "c", "persona_id": "annie", "session_epoch": 1, "generation": 1}
        playing = {"active": True}
        submitted = []

        class PlayingClient(Client):
            ready = True
            speech_active = False
            turn_id = None
            response_id = None
            speech = SimpleNamespace(output_active=lambda: playing["active"])
            _last_conversation_activity_t = 0.0

            async def submit_text(self, text, **_):
                submitted.append(text)
                return {"turn_id": "t-1"}

        coordinator = SimpleNamespace(
            event_block_reason=lambda *, model_busy, playback_active: (
                "model_busy" if model_busy else "playback_active" if playback_active else None
            ),
        )
        rt = SimpleNamespace(
            robots={"a": SimpleNamespace(session_state=lambda: dict(identity),
                                         coordinator=coordinator)},
            realtime={"a": PlayingClient()}, started=True,
        )
        service = EventService(rt)
        try:
            row = service.route("a", NormalizedEvent("sensor.pressure",
                                                     {"id": 1, "name": "额头", "level": 2},
                                                     ttl_ms=5000), "verified:a")
            await asyncio.sleep(0.05)
            assert row["status"] == "waiting" and row["reason"] == "playback_active"
            # Playback clears by timeout (no drained event emitted): _drain still delivers.
            playing["active"] = False
            for _ in range(100):
                if row["status"] == "submitted_unknown":
                    break
                await asyncio.sleep(0.02)
            assert row["status"] == "submitted_unknown" and len(submitted) == 1
        finally:
            await service.close()
    asyncio.run(run())
