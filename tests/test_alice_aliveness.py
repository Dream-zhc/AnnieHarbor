"""Alice aliveness core inheritance: OU mood, bond/scar, spent diary, echo, thoughts, daily mind, NSV, and said check."""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

from annie_adapters import RuntimeStore
from annie_adapters import inner_life_store as rows
from annie_brain.alice_aliveness import (
    BEIJING,
    DAY_MS,
    HOME_MEASURED,
    HOUR_MS,
    MIN_MS,
    AliceAffect,
    AliceDiaryNote,
    CuriosityItem,
    DailyMind,
    InnerThought,
    PaletteMood,
    PersonAttachment,
    ProactiveCandidate,
    ReceptionFeedback,
    RejectionState,
    affect_card_line,
    affect_valence_at,
    apply_attachment_signal,
    appraise_affect,
    attachment_fact_line,
    authentic_register_hint,
    bare_text,
    bid_affect,
    daily_mind_request,
    decayed_attachment,
    detect_turn_tone_signals,
    echo_fact_block,
    evaluate_user_uptake,
    feedback_intrinsic_gain,
    is_palette_hurt_here,
    learn_self_fact,
    lonely_line,
    mark_affect_let_go,
    mark_daily_mind_spent,
    mark_spent_thoughts,
    memory_similarity,
    ou_step,
    parse_alice_reflection,
    parse_daily_mind,
    parse_thought_reply,
    quoted_in_lines,
    ranked_diary_notes,
    record_her_reply,
    reflection_happy_damp,
    rejection_cost,
    rejection_level,
    render_alice_card,
    score_proactive_nsv,
    select_active_thoughts,
    select_self_facts,
    should_generate_thought,
    since_last_line,
    starter_of,
    unrecorded_person_tag,
    update_palette_mood,
    update_rejection,
)
from annie_brain.memory import MemoryService, ground_said
from annie_brain.memory_consolidate import parse_ops
from annie_core import NormalizedEvent
from annie_runtime.inner_life import InnerLifeService
from annie_runtime.realtime import visual_instructions

MORNING = int(datetime(2026, 12, 11, 10, 0, tzinfo=BEIJING).timestamp() * 1000)


# ---- 1. DynAffect OU mood ------------------------------------------------------------
def test_alice_dynaffect_ou_mood_conditional_reset_bid_and_stop_reconcile():
    v1 = ou_step(0.8, mu=HOME_MEASURED, half_life_h=1.0, dt_h=1.0, z=0.0)
    assert abs(v1 - (HOME_MEASURED + (0.8 - HOME_MEASURED) * 0.5)) < 1e-6

    # Neutral calm state returns None (never injects "心情：平静").
    assert affect_card_line(AliceAffect(at_ms=MORNING), "c1", MORNING) is None

    # Appraisal sets mood; repeated same-side close appraisal keeps original since_ms (conditional reset).
    a1 = appraise_affect(
        AliceAffect(at_ms=MORNING), word="开心", target_valence=0.65,
        why="被夸聪明了", scope="c1", now_ms=MORNING,
    )
    a2 = appraise_affect(
        a1, word="开心", target_valence=0.70,
        why="又被夸了", scope="c1", now_ms=MORNING + 10 * MIN_MS,
    )
    assert a2.appraisal_since_ms == MORNING
    line = affect_card_line(a1, "c1", MORNING + 5 * MIN_MS)
    assert line and "开心" in line and "被夸聪明了" in line

    # Fades to "还有点…" after passing half-decay.
    faded = affect_card_line(a1, "c1", MORNING + 75 * MIN_MS)
    assert faded and faded.startswith("还有点开心")

    # Stop signal suppresses stale warm mood (Alice PLAN #18 conflict guard).
    assert affect_card_line(a1, "c1", MORNING + 5 * MIN_MS, stop_context="叫我别回") is None

    # Stranger bid only returns to home, never jumps straight to happy; familiar friend lifts mood.
    low = AliceAffect(valence=-0.3, at_ms=MORNING)
    stranger_bid = bid_affect(low, who_name=None, met=False, last_to_her_ms=None, scope="c1", now_ms=MORNING + MIN_MS)
    assert abs(affect_valence_at(stranger_bid, MORNING + MIN_MS) - HOME_MEASURED) < 0.05
    friend_bid = bid_affect(
        AliceAffect(valence=HOME_MEASURED, at_ms=MORNING),
        who_name="张三", met=True, last_to_her_ms=MORNING - 3 * HOUR_MS, scope="c1", now_ms=MORNING,
    )
    assert friend_bid.valence > 0.45 and friend_bid.why == "张三来找我"

    # Let-go annotates negative mood without erasing it.
    hurt = appraise_affect(
        AliceAffect(at_ms=MORNING), word="委屈", target_valence=-0.5,
        why="被凶了", scope="c1", now_ms=MORNING,
    )
    lg = mark_affect_let_go(hurt, "c1")
    assert "已经道过歉" in (affect_card_line(lg, "c1", MORNING + MIN_MS) or "")  # she never said she let it go


# ---- 2. Dual-track bond/scar + booth stranger isolation ------------------------------
def test_alice_dual_track_attachment_and_booth_stranger_isolation():
    people = apply_attachment_signal({}, "张三", MORNING, tone="moved", valence=0.6)
    assert people["张三"].bond > 0.1 and people["张三"].scar == 0.0

    # Public insult creates deeper scar than private and accelerates bond decay.
    people = apply_attachment_signal(people, "张三", MORNING + MIN_MS, tone="hurt", is_public=True)
    assert people["张三"].scar >= 0.45
    assert "疙瘩" in (attachment_fact_line(people["张三"], "张三", MORNING + 2 * MIN_MS) or "")

    # Verbal apology only softens slightly (x0.88), does NOT instant-forgive.
    before_scar = people["张三"].scar
    people = apply_attachment_signal(people, "张三", MORNING + 3 * MIN_MS, tone="friendly", let_go=True)
    assert abs(people["张三"].scar - before_scar * 0.88) < 0.02

    # Warm interaction with another person gently dilutes unrelated scar (x0.97).
    scar_before_dilute = people["张三"].scar
    people = apply_attachment_signal(people, "李四", MORNING + 4 * MIN_MS, tone="moved", valence=0.7)
    assert people["张三"].scar < scar_before_dilute

    # Savage persona mutual banter is NOT misread as genuine scar unless stopped.
    savage_people = apply_attachment_signal(
        {}, "王五", MORNING, tone="hurt", style_id="annie-savage", stop=False,
    )
    assert savage_people["王五"].scar == 0.0

    # Deep scar accelerates bond decay relative to clean bond.
    clean = decayed_attachment(PersonAttachment(bond=0.8, scar=0.0, at_ms=MORNING), MORNING + 7 * DAY_MS)
    scarred = decayed_attachment(PersonAttachment(bond=0.8, scar=0.6, at_ms=MORNING), MORNING + 7 * DAY_MS)
    assert scarred.bond < clean.bond * 0.5

    # Booth stranger ephemeral isolation: after 5 min, completely reset to 0.
    stranger = PersonAttachment(bond=0.2, scar=0.5, at_ms=MORNING)
    reset = decayed_attachment(stranger, MORNING + 6 * MIN_MS, ephemeral=True)
    assert reset.bond == 0.0 and reset.scar == 0.0


# ---- 3. Spent diary, Jaccard collapse, and repeated-opener echo ----------------------
def test_alice_diary_spent_soft_spent_collapse_and_echo_starters():
    notes = [
        AliceDiaryNote(text="刚才和访客聊了展厅机械臂", about=None, scope="c1", at_ms=MORNING, importance=5, shock=0.1),
        AliceDiaryNote(text="刚才和访客聊了展厅机械臂很酷", about=None, scope="c1", at_ms=MORNING + MIN_MS, importance=5, shock=0.1),
        AliceDiaryNote(text="张三说拿到梦校offer特别激动", about="张三", scope="c1", at_ms=MORNING + 2 * MIN_MS, importance=8, shock=0.5),
    ]
    # Before speaking again: duplicate collapsed (only newer ordinary + high-importance kept).
    before = ranked_diary_notes(notes, MORNING + 5 * MIN_MS, scope="c1", target="张三", spoke_at_ms=0)
    assert len(before) == 2

    # After she speaks again in c1: ordinary note is spent, high-importance/shock note stays warm (softSpentMs).
    after = ranked_diary_notes(
        notes, MORNING + 10 * MIN_MS, scope="c1", target="张三", spoke_at_ms=MORNING + 6 * MIN_MS,
    )
    assert [n.text for n in after] == ["张三说拿到梦校offer特别激动"]

    # Repeated opener detection (Alice ADR-109).
    assert starter_of("“其实我觉得这个挺有意思的”") == "其实"
    block, repeated = echo_fact_block(
        [
            (MORNING, "其实我刚才就在看你手里的杯子"),
            (MORNING + MIN_MS, "其实我觉得这事没那么复杂"),
            (MORNING + 2 * MIN_MS, "行吧，那你先说说看"),
        ],
        MORNING + 3 * MIN_MS,
    )
    assert block and "其中重复起手：「其实」2次" in block
    assert repeated == [("其实", 2)]


# ---- 4. Verbatim quote provenance (said) in memory consolidation ---------------------
def test_alice_memory_said_provenance_blocks_fabricated_profiles(tmp_path):
    assert bare_text("“我家猫叫年糕！”") == "我家猫叫年糕"
    assert quoted_in_lines(["我家里养了只橘猫叫年糕"], "猫叫年糕")
    assert not quoted_in_lines(["今天展厅人好多啊"], "性格内向")

    parsed = parse_ops(json.dumps({
        "ops": [
            {"op": "add", "kind": "semantic", "said": "我家猫叫年糕", "text": "用户养了一只叫年糕的猫", "importance": 0.7},
            {"op": "add", "kind": "persona", "said": "他很喜欢损人", "text": "用户性格嘴硬喜欢和人抬杠", "importance": 0.6},
        ],
    }, ensure_ascii=False), {})
    checked = ground_said(parsed, ["我家猫叫年糕，平时特别粘人"])
    assert not checked[0].get("ungrounded")
    assert checked[1].get("ungrounded") is True

    class FabricatingChat:
        async def close(self):
            pass

        async def complete(self, _sys, _usr, *, max_tokens):
            return json.dumps({
                "ops": [
                    {"op": "add", "kind": "semantic", "said": "平时喝美式", "text": "用户平时喝美式咖啡", "importance": 0.6},
                    {"op": "add", "kind": "semantic", "said": "我是工程师", "text": "用户是软件工程师", "importance": 0.7},
                ],
            }, ensure_ascii=False)

    async def run():
        store = RuntimeStore(tmp_path / "mem.db")
        store.migrate()
        svc = MemoryService(store, FabricatingChat(), ("a",))
        await svc._consolidate(
            "a", "annie", "c1",
            [(MORNING, "我平时喝美式不加糖", "够苦的")],
            {"turn_id": "t1", "created_ms": MORNING},
        )
        saved = await svc.list("a", "annie")
        assert [row["text"] for row in saved] == ["用户平时喝美式咖啡"]
        await svc.close()

    asyncio.run(run())


# ---- 5. NSV > 0 equilibrium silence & daily mind & thoughts --------------------------
def test_alice_nsv_equilibrium_silence_and_daily_mind_spent():
    cand = ProactiveCandidate(
        key="curiosity:1", drive="curiosity", raw_pressure=0.85, kappa=1.0,
        intent="好奇今天怎么这么多小朋友来展厅",
    )
    fresh_nsv = score_proactive_nsv(cand, proactive_count_1h=0, reciprocity_unanswered=0)
    assert fresh_nsv > 0

    # Deep scar or repeated unanswered proactive remarks push NSV <= 0 (choose silence).
    unanswered_nsv = score_proactive_nsv(cand, proactive_count_1h=3, reciprocity_unanswered=4)
    assert unanswered_nsv <= 0
    scarred_nsv = score_proactive_nsv(
        cand, attachment=PersonAttachment(bond=0.2, scar=0.7, at_ms=MORNING), now_ms=MORNING,
    )
    assert scarred_nsv <= 0

    # Daily mind parsing & spent eviction.
    sys_p, usr_p = daily_mind_request(MORNING, recent_experiences=["有人轻轻按了你的额头"])
    assert "固定在桌面" in sys_p and "不吃不喝" in sys_p
    daily = parse_daily_mind(json.dumps({
        "ongoing": [{"text": "琢磨展厅大家为什么老爱戳我额头", "from": "按了你的额头"}],
        "curiosities": [{"topic": "咖啡香味", "hook": "刚才飘过来一股烤焦的味道，好奇是谁带的", "from": "闻到一股"}],
    }, ensure_ascii=False), "2026-12-11", MORNING, sources=["有人轻轻按了你的额头", "闻到一股说不上来的气味"])
    assert daily is not None and len(daily.curiosities) == 1
    assert not daily.curiosities[0].spent
    spent_daily = mark_daily_mind_spent(daily, "对了，刚才闻到一股咖啡香味，是不是你带的？")
    assert spent_daily is not None and spent_daily.curiosities[0].spent is True

    # Gated inner monologue & card rendering.
    assert should_generate_thought(appraisal_choice="neutral", turn_index=1, user_text="今天展厅人真多", reply_text="是啊")
    assert not should_generate_thought(appraisal_choice="neutral", turn_index=1, user_text="嗯", reply_text="好")
    assert parse_thought_reply('{"thought": "嘴上说随便，其实挺想看他拿的啥"}') == "嘴上说随便，其实挺想看他拿的啥"
    thoughts = [InnerThought(text="他居然说我像猫，等下得逗回来", scope="c1", at_ms=MORNING)]
    assert len(select_active_thoughts(thoughts, MORNING + 2 * MIN_MS, scope="c1")) == 1
    assert mark_spent_thoughts(thoughts, "你说我像猫，等下我可得逗回来", scope="c1")[0].spent is True
    assert memory_similarity("abcde", "abcde") == 1.0
    card = render_alice_card(
        thoughts=thoughts, daily_mind=daily, now_ms=MORNING + MIN_MS,
    )
    assert "心里还记着（只有我自己知道）" in card and "咖啡香味" in card


# ---- 6. InnerLifeService runtime integration with Alice background chat --------------
def test_inner_life_service_generates_alice_thought_daily_mind_and_echo(tmp_path):
    class FakeAliceChat:
        model = "qwen3.8-flash-test"

        def __init__(self):
            self.calls = []

        async def close(self):
            pass

        async def complete(self, system, user, *, max_tokens=200):
            self.calls.append((system, user))
            if "内心独白" in system:
                return json.dumps({"thought": "居然夸我机灵，嘴上先谦虚两句心里得意着呢"}, ensure_ascii=False)
            return json.dumps({
                "ongoing": [{"text": "记着今天谁夸了我", "from": "碰了你的额头"}],
                "curiosities": [{"topic": "额头", "hook": "怎么老有人先碰我额头", "from": "碰了你的额头"}],
            }, ensure_ascii=False)

    class FakeClient:
        def __init__(self):
            self.changed = 0
            self.events = []
            self.speakers = SimpleNamespace(public=lambda: {"status": "matched", "name": "张三"})
            self.persona_snapshot = {"style_id": "annie"}

        def active_persona_profile(self):
            return {"label": "机灵", "self": "爱面子"}

        def inner_changed(self):
            self.changed += 1

        def publish(self, kind, **fields):
            self.events.append({"kind": kind, **fields})

        async def ask_decision(self, _state, _questions):
            return {"mood": {"choice": "happy", "confidence": 0.9}}, "d3-test"

    async def run():
        store = RuntimeStore(tmp_path / "alice_rt.db")
        store.migrate()
        clock = {"now": MORNING}
        client = FakeClient()
        alice_chat = FakeAliceChat()
        runtime = SimpleNamespace(
            store=store,
            robots={"a": SimpleNamespace(chat_id="c1", persona_id="annie")},
            realtime={"a": client},
            room_monitors={},
        )
        svc = InnerLifeService(runtime, alice_chat=alice_chat, clock=lambda: clock["now"])
        await svc.start()
        try:
            svc.on_turn("a", chat_id="c1", user_text="小安妮你反应好快呀",
                        reply_text="其实平时懒得发挥而已", input_mode="audio", client=client)
            svc.on_turn("a", chat_id="c1", user_text="那你今天心情怎么样",
                        reply_text="其实挺不错的呀", input_mode="audio", client=client)
            svc.on_event("a", NormalizedEvent(kind="sensor.touch", source="s", payload={"id": 1, "level": 1}))
            svc.tick()
            for _ in range(50):
                if not svc.tasks:
                    break
                await asyncio.gather(*list(svc.tasks), return_exceptions=True)

            hint = svc.hint("a")
            assert "心里还记着（只有我自己知道）" in hint
            assert "嘴上先谦虚两句" in hint
            assert "怎么老有人先碰我额头" in hint
            assert "重复起手：「其实」2次" in hint

            snap = svc.snapshot("a")
            assert snap["alice"]["active"] is True
            assert len(snap["alice"]["thoughts"]) >= 1
            assert snap["alice"]["daily_mind"]["ongoing"] == ["记着今天谁夸了我"]
            assert snap["alice"]["echo"]["repeated_starters"] == [["其实", 2]]
            assert snap["alice"]["attachment"]["bond"] > 0

            # Persistence check across restart + forget_person cascade.
            stored_att = rows.load_attachments(store, "a")
            assert "张三" in stored_att
            assert rows.latest_daily_mind(store, "a")["day_key"] == "2026-12-11"
            svc.on_person_forgotten("a", "张三")
            for _ in range(50):
                if not svc.tasks:
                    break
                await asyncio.gather(*list(svc.tasks), return_exceptions=True)
            assert "张三" not in svc.attachments["a"]
            assert "张三" not in rows.load_attachments(store, "a")
        finally:
            await svc.close()

    asyncio.run(run())


# ---- 7. Prompt deduplication verification --------------------------------------------
def test_visual_instructions_is_deduplicated_and_preserves_invariants():
    scene = "眼前是一位穿着灰色外套的朋友在微笑。"
    out = visual_instructions("", scene, fresh=False)
    assert len(out) < 680  # slimmed down from 1,025 chars
    assert "换成你的视角" in out
    assert "先调用look_closely" in out
    assert "不能用记忆或以前对话里的名字称呼对方" in out


# ---- 8. Full Alice parity: tone/rejection, feedback, paletteAuthentic, reflect & self ----
def test_alice_tone_rejection_feedback_and_palette_hurt_lock():
    stop_sig = detect_turn_tone_signals("行了别说了，话真多，闭嘴吧")
    assert stop_sig.stop is True and stop_sig.hush is True and stop_sig.tone == "hostile"

    rej = update_rejection(RejectionState(), "小陈", MORNING, stop_sig)
    assert rejection_level(rej, MORNING) > 0.8
    assert rejection_cost(rej, MORNING) > 0.6
    assert reflection_happy_damp(rejection_level(rej, MORNING)) < 0.4

    # Palette locks into deep-hurt mode (no cheerful banter registers).
    pm = update_palette_mood(PaletteMood(), "c1", MORNING, signals=stop_sig)
    assert is_palette_hurt_here(pm, "c1", MORNING + 5 * MIN_MS) is True
    hurt_line, deep_hurt = authentic_register_hint(pm, scope="c1", now_ms=MORNING + MIN_MS, turn_seq=2)
    assert deep_hurt is True and hurt_line and "真委屈" in hurt_line

    # Explicit apology softens palette lock and clears that person's rejection entry.
    apol_sig = detect_turn_tone_signals("刚才说重了，对不住啊")
    assert apol_sig.let_go is True
    rej2 = update_rejection(rej, "小陈", MORNING + 2 * MIN_MS, apol_sig)
    assert rejection_level(rej2, MORNING + 2 * MIN_MS) == 0.0
    pm2 = update_palette_mood(pm, "c1", MORNING + 2 * MIN_MS, signals=apol_sig)
    assert is_palette_hurt_here(pm2, "c1", MORNING + 2 * MIN_MS) is False

    # Normal warm mode includes balanced registers & respects high-contrast savage/deadpan styles.
    normal_line, deep_hurt2 = authentic_register_hint(pm2, scope="c1", now_ms=MORNING + 3 * MIN_MS, turn_seq=3)
    assert deep_hurt2 is False and normal_line and "▸" in normal_line
    savage_line, _ = authentic_register_hint(pm2, scope="c1", now_ms=MORNING + 3 * MIN_MS, style_id="annie-savage")
    assert savage_line and "▸" not in savage_line

    # Positive reception feedback loop boosts on warm uptake, never on cold/stop (ADR-267).
    fb = record_her_reply(ReceptionFeedback(), MORNING, proactive=True)
    fb_cold, lift_cold, _ = evaluate_user_uptake(fb, MORNING + 10_000, stop_sig)
    assert lift_cold == 0.0
    fb_warm, lift_warm, why = evaluate_user_uptake(
        fb, MORNING + 10_000, detect_turn_tone_signals("哈哈有意思", appraisal_choice="happy"), who_name="小陈"
    )
    assert lift_warm > 0 and why and "小陈" in why
    assert 0.65 <= feedback_intrinsic_gain(0.5) <= 1.45


def test_alice_subjective_reflection_self_facts_and_time_gap_guards():
    turns = [
        ("你喜欢晴天还是下雨天？", "晴天吧，亮堂堂的看着舒服。"),
        ("豆腐脑吃甜的还是咸的？", "咸的，甜的太腻了。"),
    ]
    raw = json.dumps({
        "entries": [{"about": "阿杰", "text": "和阿杰聊甜咸豆腐脑挺乐的", "importance": 6, "private": False}],
        "mood": {"word": "开心", "why": "聊得挺投机", "level": 3, "private": False},
        "self": [
            {"said": "亮堂堂的看着舒服", "text": "喜欢晴天", "replaces": None, "private": False},
            {"said": "没说过的编造原话", "text": "爱吃辣火锅", "replaces": None, "private": False},
        ],
    }, ensure_ascii=False)
    parsed = parse_alice_reflection(raw, turns, who="阿杰")
    assert len(parsed["entries"]) == 1 and parsed["entries"][0]["importance"] == 6
    assert parsed["mood"]["valence"] == 0.5
    # `said` hard verification keeps "喜欢晴天" and rejects hallucinated "爱吃辣火锅".
    assert [s["text"] for s in parsed["self"]] == ["喜欢晴天"]

    facts = learn_self_fact([], text="喜欢晴天", said="亮堂堂的看着舒服", scope="c1", at_ms=MORNING)
    # Active-segment suppression: hidden while still in same conversation segment.
    assert select_self_facts(facts, MORNING + MIN_MS, scope="c1", segment_start_ms=MORNING) == []
    # Visible in a later conversation segment.
    assert len(select_self_facts(facts, MORNING + HOUR_MS, scope="c1", segment_start_ms=MORNING + 50 * MIN_MS)) == 1

    assert since_last_line(MORNING, MORNING + 5 * MIN_MS) is None
    assert since_last_line(MORNING, MORNING + 20 * MIN_MS) == "离上一句已经过了好一会儿"
    assert since_last_line(MORNING, MORNING + 2 * HOUR_MS) == "离上一句已经过了约2小时"
    assert lonely_line(MORNING, MORNING + 5 * HOUR_MS) is not None
    assert "记不清" in (unrecorded_person_tag("阿杰", has_facts=False) or "")
    assert unrecorded_person_tag("阿杰", has_facts=True) is None


def test_inner_life_service_instant_hurt_lock_and_4turn_alice_reflection(tmp_path):
    class FakeAliceChat:
        model = "qwen3.8-flash-test"

        async def close(self):
            pass

        async def complete(self, system, user, *, max_tokens=200):
            if "主观小日记" in system:
                return json.dumps({
                    "entries": [{"about": "小陈", "text": "被小陈突然嫌烦叫闭嘴，心里有点堵", "importance": 8, "private": True}],
                    "mood": {"word": "委屈", "why": "被嫌烦", "level": 1, "private": False},
                    "self": [{"said": "行，我不说了", "text": "被无礼对待会冷下来", "replaces": None, "private": False}],
                }, ensure_ascii=False)
            return json.dumps({"thought": "被叫闭嘴真有点堵得慌"}, ensure_ascii=False)

    class FakeClient:
        def __init__(self):
            self.speakers = SimpleNamespace(public=lambda: {"status": "matched", "name": "小陈"})
            self.persona_snapshot = {"style_id": "annie"}

        def active_persona_profile(self):
            return {"label": "机灵", "self": "爱面子"}

        def inner_changed(self):
            pass

        def publish(self, kind, **fields):
            pass

        async def ask_decision(self, _state, _questions):
            return {"mood": {"choice": "neutral", "confidence": 0.6}}, "d3-test"

    async def run():
        store = RuntimeStore(tmp_path / "alice_hurt.db")
        store.migrate()
        clock = {"now": MORNING}
        client = FakeClient()
        runtime = SimpleNamespace(
            store=store,
            robots={"a": SimpleNamespace(chat_id="c1", persona_id="annie")},
            realtime={"a": client},
            room_monitors={},
        )
        svc = InnerLifeService(runtime, alice_chat=FakeAliceChat(), clock=lambda: clock["now"])
        await svc.start()
        try:
            # 0ms synchronous hurt detection BEFORE any async task finishes.
            svc.on_turn("a", chat_id="c1", user_text="别说了，话真多，闭嘴吧",
                        reply_text="行，我不说了", input_mode="audio", client=client)
            hint_now = svc.hint("a")
            assert "真委屈" in hint_now
            assert svc.snapshot("a")["alice"]["palette_hurt"] is True
            assert svc.snapshot("a")["alice"]["rejection_level"] > 0

            # Reach 4 turns to trigger Alice subjective reflection + self_facts persistence.
            for idx in range(3):
                clock["now"] += 15_000
                svc.on_turn("a", chat_id="c1", user_text=f"继续聊聊第{idx + 2}句",
                            reply_text="行，我不说了", input_mode="audio", client=client)
            for _ in range(50):
                if not svc.tasks:
                    break
                await asyncio.gather(*list(svc.tasks), return_exceptions=True)

            snap = svc.snapshot("a")["alice"]
            assert snap["stats"]["reflect_runs"] >= 1
            assert any("冷下来" in sf["text"] for sf in snap["self_facts"])
            assert len(rows.load_alice_self_facts(store, "a")) >= 1

            # Chat delete cascades self_facts cleanup.
            svc.on_chat_deleted("a", "c1")
            for _ in range(50):
                if not svc.tasks:
                    break
                await asyncio.gather(*list(svc.tasks), return_exceptions=True)
            assert svc.self_facts["a"] == []
            assert rows.load_alice_self_facts(store, "a") == []
        finally:
            await svc.close()

    asyncio.run(run())


def test_annie_register_palette_has_all_twelve_registers_and_zero_sticky_catchphrases():
    from pathlib import Path
    from annie_brain.persona import load_personas

    profiles = load_personas(Path(__file__).resolve().parents[1] / "config" / "personas.toml")
    annie = profiles["annie"]
    for sticky in ("这题我会", "我跟你讲个冷知识", "最爱冷知识", "妙啊", "更离谱的想法", "行吧", "好家伙"):
        assert sticky not in annie["quirks"] and sticky not in annie["style"]

    normal_line, deep_hurt = authentic_register_hint(PaletteMood(), scope="c1", now_ms=MORNING, turn_seq=1)
    assert deep_hurt is False and normal_line
    for reg in ("温柔", "撒娇", "嘴硬", "逗人", "认真", "关心", "委屈", "兴奋", "平淡", "有主见", "害羞", "分享"):
        assert f"▸ {reg}：" in normal_line
    # Zero verbatim quotable sentences that Realtime audio models copy-paste across turns.
    assert "「" not in normal_line and "怪不好意思的" not in normal_line and "想吐槽我听着" not in normal_line

    # Explicit brush-off and rude dismissal trigger immediate synchronous signals.
    rude = detect_turn_tone_signals("你嘴怎么这么欠啊，真够烦的，滚一边去")
    assert rude.stop is True and rude.hush is True and rude.tone == "hostile"
    aloof = detect_turn_tone_signals("哦")
    assert aloof.aloof is True and aloof.tone == "cold"
