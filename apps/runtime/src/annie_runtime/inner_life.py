"""Her mood, her own day, what is still open and Alice aliveness state, per robot.

Beside the reply path, never on it: accepted events change a small state at
once, the decision model reads a finished exchange in the background, a
gated lightweight model captures candid inner thoughts & daily curiosities
(annie_brain.alice_aliveness), a finished conversation becomes one diary line
plus any open threads, and each night the day becomes a few impressions.
The Realtime client is nudged only when the hint text it would send has changed.

Her own wish to speak competes via Alice's equilibrium-silence NSV > 0 calculus
and goes out as an ``inner.thought`` event through the same Event Router / Speak
Policy / TurnCoordinator queue as a greeting.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from dataclasses import replace
from datetime import timedelta

from annie_adapters import inner_life_store as rows
from annie_brain.alice_aliveness import (
    DIARY_SALIENCE_RETAIN_MS,
    REFLECT_INVOLVED_TURNS,
    AliceAffect,
    AliceDiaryNote,
    DailyMind,
    InnerThought,
    PaletteMood,
    PersonAttachment,
    ProactiveCandidate,
    ReceptionFeedback,
    RejectionState,
    SelfFact,
    affect_card_line,
    affect_valence_at,
    alice_reflect_request,
    apply_attachment_signal,
    appraise_affect,
    attachment_fact_line,
    authentic_register_hint,
    bid_affect,
    daily_mind_request,
    decayed_attachment,
    detect_turn_tone_signals,
    echo_fact_block,
    evaluate_user_uptake,
    feedback_intrinsic_gain,
    is_palette_hurt_here,
    is_plain_acknowledgement,
    learn_self_fact,
    lonely_line,
    mark_affect_let_go,
    mark_daily_mind_spent,
    mark_spent_thoughts,
    parse_alice_reflection,
    parse_daily_mind,
    parse_thought_reply,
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
    thought_request,
    unrecorded_person_tag,
    update_palette_mood,
    update_rejection,
)
from annie_brain.dialogue_voice import SharedSpeech
from annie_brain.inner_life import (
    APPRAISAL_QUESTION,
    LONELY_REASON,
    MOOD_APPRAISAL,
    PROACTIVE_GAP_MS,
    PROACTIVE_PER_HOUR,
    QUIET_BEFORE_MS,
    THOUGHT_THRESHOLD,
    THREAD_TTL_MS,
    TURN_ENERGY_COST,
    Mood,
    appraisal_feeling,
    appraisal_question,
    beijing_day,
    day_start_ms,
    energy_label,
    event_feeling,
    feel,
    moment_now,
    mood_hint,
    mood_label,
    mood_text,
    my_day,
    parse_reflection,
    parse_summary,
    public_day,
    reflection_hint,
    reflection_request,
    repeats,
    same_thread,
    settle,
    summary_line,
    summary_request,
    thought_prompt,
    thread_visible,
    threads_hint,
)
from annie_brain.topics import (
    TOPICS_REFRESH_MS,
    TOPICS_TOKENS,
    day_period,
    parse_topics,
    topics_hint,
    topics_request,
)
from annie_core import NormalizedEvent

from annie_runtime.presence import DialoguePresence

log = logging.getLogger(__name__)
TICK_SECONDS = 10
DAY_ROWS = 200  # in-memory recent lines per robot; SQLite keeps keep_days
MAX_STRETCH_TURNS = 16
SUMMARY_TIMEOUT_SECONDS = 12
REFLECTION_TIMEOUT_SECONDS = 20
APPRAISAL_TIMEOUT_SECONDS = 3
ALICE_THOUGHT_TIMEOUT_SECONDS = 5
DAILY_MIND_TIMEOUT_SECONDS = 10
REFLECT_FROM_HOUR = 3  # look back on yesterday once it is past 03:00 Beijing
REFLECTION_PEOPLE_KEPT = 30
QUIET_AFTER_SLEEP_SECONDS = 30 * 60  # after “退下/闭嘴” her own remarks wait
THOUGHT_TTL_MS = 20_000
MAX_TASKS = 32
MAX_THOUGHT_BUFFER = 24
MAX_ALICE_NOTES = 40
MAX_RECENT_REPLIES = 12
NEW_AUDIENCE_MS = 60_000  # nobody in view this long: the next face is not the one who ignored her

_TONE_TARGET_VALENCE = {
    "happy": 0.55,
    "moved": 0.65,
    "hurt": -0.45,
    "worried": -0.25,
    "bored": -0.20,
    "startled": -0.15,
}
_TONE_WORD = {
    "happy": "心情不错",
    "moved": "心里暖暖的",
    "hurt": "有点委屈",
    "worried": "有点担心",
    "bored": "有点闷",
    "startled": "有点被吓到",
}


class InnerLifeService:
    def __init__(self, runtime, *, summarizer=None, topics_chat=None, alice_chat=None,
                 close_seconds=120, keep_days=7, clock=None):
        self.runtime = runtime
        self.store = runtime.store
        self.summarizer = summarizer
        self.topics_chat = topics_chat
        self.alice_chat = alice_chat
        self.close_ms = int(close_seconds * 1000)
        self.keep_ms = int(keep_days * 86_400_000)
        self.clock = clock or (lambda: time.time_ns() // 1_000_000)
        robots = tuple(runtime.robots)
        self.moods = {robot_id: Mood() for robot_id in robots}
        self.day = {robot_id: [] for robot_id in robots}  # newest first
        self.threads = {robot_id: [] for robot_id in robots}  # open, newest first
        self.reflection = dict.fromkeys(robots)
        self.stretch = dict.fromkeys(robots)
        self.shared_speech = SharedSpeech()
        self.reply_owner = {robot_id: {} for robot_id in robots}
        self.person_tasks = {}
        self.deleted = {robot_id: deque(maxlen=32) for robot_id in robots}
        self.notified = dict.fromkeys(robots, "")
        self.proactive = {robot_id: deque(maxlen=16) for robot_id in robots}
        self.thought_keys = {robot_id: deque(maxlen=64) for robot_id in robots}
        self.thought_state = {robot_id: {"status": "idle"} for robot_id in robots}
        self.reflect_tried = dict.fromkeys(robots)
        self.topics = {robot_id: [] for robot_id in robots}
        self.topics_tried = dict.fromkeys(robots)
        self.topics_epoch = dict.fromkeys(robots, 0)
        # Alice aliveness state (per robot, strictly off voice hot path)
        self.affect = {robot_id: AliceAffect() for robot_id in robots}
        self.attachments = {robot_id: {} for robot_id in robots}
        self.stranger_attachment = {robot_id: PersonAttachment() for robot_id in robots}
        self.palette_mood = {robot_id: PaletteMood() for robot_id in robots}
        self.rejection = {robot_id: RejectionState() for robot_id in robots}
        self.feedback = {robot_id: ReceptionFeedback() for robot_id in robots}
        self.self_facts = {robot_id: [] for robot_id in robots}
        self.involvement = {robot_id: {} for robot_id in robots}
        self.last_turn_ms = dict.fromkeys(robots)
        self.last_stop_text = dict.fromkeys(robots, "")
        self.alice_thoughts = {robot_id: [] for robot_id in robots}
        self.alice_notes = {robot_id: [] for robot_id in robots}
        self.recent_replies = {robot_id: {} for robot_id in robots}
        self.spoke_at = {robot_id: {} for robot_id in robots}
        self.daily_mind = dict.fromkeys(robots)
        self.daily_mind_tried = dict.fromkeys(robots)
        self.unanswered_proactive = dict.fromkeys(robots, 0)
        self.alone_since = dict.fromkeys(robots)
        self.mood_scope = dict.fromkeys(robots)  # whose doing the current mood reason is
        self.audience = dict.fromkeys(robots, 0)  # goes up when everyone has left
        self.heard_from = {robot_id: deque(maxlen=8) for robot_id in robots}  # (chat, name, audience)
        self.last_felt = dict.fromkeys(robots)  # the last appraisal her own mood word gave
        self.turn_seq = dict.fromkeys(robots, 0)
        self.body_seq = dict.fromkeys(robots, 0)
        self.alice_stats = {
            robot_id: {
                "thoughts_generated": 0, "thought_failures": 0,
                "stale_thoughts_dropped": 0, "daily_mind_runs": 0,
                "daily_mind_failures": 0, "reflect_runs": 0,
                "reflect_failures": 0, "last_nsv": None,
            }
            for robot_id in robots
        }
        self.locks = {robot_id: asyncio.Lock() for robot_id in robots}
        self.stats = {robot_id: {"appraisals": 0, "appraisal_failures": 0,
                                 "summaries": 0, "summary_failures": 0,
                                 "reflections": 0, "reflection_failures": 0,
                                 "thoughts_spoken": 0, "write_failures": 0,
                                 "last_appraisal": None}
                      for robot_id in robots}
        self.tasks = set()
        self.worker = None
        self.started = False

    async def start(self):
        now = self.clock()
        for robot_id in self.moods:
            row = await asyncio.to_thread(rows.load_mood, self.store, robot_id)
            self.moods[robot_id] = Mood.from_row(row)
            self.day[robot_id] = await asyncio.to_thread(
                rows.recent_experiences, self.store, robot_id,
                since_ms=now - 2 * 86_400_000, limit=DAY_ROWS)
            self.threads[robot_id] = await asyncio.to_thread(
                rows.open_threads, self.store, robot_id, since_ms=now - THREAD_TTL_MS)
            self.reflection[robot_id] = await asyncio.to_thread(
                rows.latest_reflection, self.store, robot_id)
            raw_att = await asyncio.to_thread(rows.load_attachments, self.store, robot_id)
            self.attachments[robot_id] = {
                person: PersonAttachment.from_dict(data) for person, data in raw_att.items()
            }
            raw_daily = await asyncio.to_thread(rows.latest_daily_mind, self.store, robot_id)
            parsed_daily = DailyMind.from_dict(raw_daily)
            if parsed_daily is not None and parsed_daily.day_key == beijing_day(now).isoformat():
                self.daily_mind[robot_id] = parsed_daily
            raw_notes = await asyncio.to_thread(
                rows.recent_alice_notes, self.store, robot_id,
                since_ms=now - DIARY_SALIENCE_RETAIN_MS, limit=MAX_ALICE_NOTES,
            )
            self.alice_notes[robot_id] = [
                AliceDiaryNote(
                    note_id=item["id"], text=item["text"], about=item["about"],
                    scope=item["scope"], at_ms=item["created_ms"],
                    importance=item["importance"], shock=item["shock"],
                    private=bool(item["private"]),
                )
                for item in raw_notes
            ]
            raw_self = await asyncio.to_thread(rows.load_alice_self_facts, self.store, robot_id)
            self.self_facts[robot_id] = [
                SelfFact(
                    fact_id=item["id"], text=item["text"], said=item["said"],
                    scope=item["scope"], at_ms=item["updated_ms"],
                    stability_days=item["stability_days"], count=item["count"],
                    private=bool(item["private"]),
                )
                for item in raw_self
            ]
        self.started = True
        self.worker = asyncio.create_task(self._run(), name="inner-life")

    async def close(self):
        self.started = False
        pending = [*self.tasks, *([self.worker] if self.worker else [])]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        self.tasks.clear()
        self.worker = None
        if self.summarizer is not None and hasattr(self.summarizer, "close"):
            await self.summarizer.close()
        if (self.alice_chat is not None and self.alice_chat is not self.summarizer
                and hasattr(self.alice_chat, "close")):
            await self.alice_chat.close()

    # ---- what the Realtime session and the idle planner read ----------------------
    def _current_chat_id(self, robot_id):
        return getattr(self.runtime.robots.get(robot_id), "chat_id", None) or ""

    @staticmethod
    def _feeling_scope(chat_id, who):
        """Whose words a feeling belongs to. One booth Chat is many people: keyed by Chat alone,
        a stranger's insult was held against the friend who came half an hour later."""
        return f"@{who}" if who else chat_id

    def _mood_with(self, robot_id, who):
        """Her mood as told in front of ``who``. “对方” in a reason is whoever caused it; read to the
        next visitor it blamed them (12-25: “刚才被李四呛了几句”, said to 李四 about a stranger)."""
        mood = self.moods[robot_id]
        here = self._feeling_scope(self._current_chat_id(robot_id), who)
        if "对方" in mood.reason and self.mood_scope[robot_id] != here:
            return replace(mood, reason=mood.reason.replace("对方", "刚才另一个人") + "，不关眼前这位的事")
        if self.mood_scope[robot_id] != here and not mood.reason.startswith("有人"):
            # A saved mood can contain a former partner's name even after a restart.
            return replace(mood, reason="", reason_ms=None)
        return mood

    def company(self, robot_id):
        """Who is in front of her now, as a tag to put on what is said."""
        return self._partner(robot_id), self.audience.get(robot_id, 0)

    def same_company(self, robot_id, tag):
        """Whether words tagged earlier were said by, or to, the person here now."""
        (name, audience), who = tag, self._partner(robot_id)
        return name == who if name and who else audience >= self.audience.get(robot_id, 0)

    def _changed_line(self, robot_id, chat_id, who):
        """One session holds the words of everyone at the booth. The better the model remembers,
        the harder it blames: “你刚才骂我的时候可没这么客气”, to a friend who had just walked in."""
        others = any(
            chat == chat_id and (name != who if name and who else audience < self.audience[robot_id])
            for chat, name, audience in self.heard_from[robot_id])
        return (f"换人了：前面聊天里有些话是别人说的，那个人已经走了，不是{who or '眼前这位'}说的，"
                "别接着那些话往下说，更别算到TA头上" if others else None)

    def _active_thoughts(self, robot_id, now, chat_id, who):
        return select_active_thoughts(
            [t for t in self.alice_thoughts[robot_id] if who and t.about == who],
            now, scope=chat_id,
        )

    def _recent_replies(self, robot_id, chat_id, who):
        if self.reply_owner[robot_id].get(chat_id) != (who, self.audience[robot_id]):
            return []
        return list(self.recent_replies[robot_id].get(chat_id, ()))

    def _alice_card(self, robot_id, now, who, *, mood_shown=False):
        chat_id = self._current_chat_id(robot_id)
        client = self.runtime.realtime.get(robot_id)
        style_id, _label, _self = self._client_style(client)
        partner_att = self.attachments[robot_id].get(who) if who else None
        partner_dec = decayed_attachment(partner_att, now) if partner_att else None
        stranger_dec = decayed_attachment(self.stranger_attachment[robot_id], now, ephemeral=True)
        active_scar = (partner_dec.scar if partner_dec else 0.0) if who else stranger_dec.scar
        relation_line = (
            attachment_fact_line(partner_att, who, now) if who else None
        )
        thoughts = self._active_thoughts(robot_id, now, chat_id, who)
        diary_notes = ranked_diary_notes(
            [n for n in self.alice_notes[robot_id] if who and n.about == who],
            now, scope=chat_id, target=who,
            spoke_at_ms=self.spoke_at[robot_id].get(chat_id, 0),
            attachment_map=self.attachments[robot_id], limit=2,
        )
        stretch = self.stretch[robot_id]
        segment_start = (
            stretch["started_ms"] if stretch is not None and stretch["chat_id"] == chat_id else None
        )
        self_facts = select_self_facts(
            [f for f in self.self_facts[robot_id] if not f.private],
            now, scope=chat_id, segment_start_ms=segment_start,
        )
        recent = self._recent_replies(robot_id, chat_id, who)
        echo_block, repeated = echo_fact_block(recent, now, max_lines=3)
        if not repeated and len(recent) < 3:
            echo_block = None
        daily = self.daily_mind[robot_id]
        if daily is not None and daily.day_key != beijing_day(now).isoformat():
            daily = None
        # Alice affect_card_line with stop-conflict reconciliation. The mood is said once: not
        # “很开心” above and “心情不错” here for the same touch.
        feeling_scope = self._feeling_scope(chat_id, who)
        mood_line = None if mood_shown else affect_card_line(
            self.affect[robot_id], feeling_scope, now, stop_context=self.last_stop_text[robot_id],
        )
        # Mood-gated authentic register (Alice POOL_AUTHENTIC cadence: always active from turn 0
        # so Realtime inherits Alice's short, relaxed, un-preachy rhythm immediately).
        register_line, deep_hurt = authentic_register_hint(
            self.palette_mood[robot_id], scope=feeling_scope, now_ms=now,
            turn_seq=self.turn_seq[robot_id], style_id=style_id, scar=active_scar,
            stranger=who is None,
        )
        time_gap = (
            since_last_line(self.last_turn_ms[robot_id], now)
            or lonely_line(self.affect[robot_id].sought_at_ms, now)
        )
        refl = self.reflection[robot_id]
        has_known_facts = bool(
            (who and any(row["person"] == who for row in self.threads[robot_id]))
            or (who and any(n.about == who for n in self.alice_notes[robot_id]))
            or (who and refl and who in (refl.get("people") or {}))
        )
        unrecorded = (
            unrecorded_person_tag(who, has_facts=has_known_facts)
            if (who and self.turn_seq[robot_id] > 0) else None
        )
        return render_alice_card(
            changed_line=self._changed_line(robot_id, chat_id, who),
            mood_line=mood_line,
            time_gap_line=time_gap,
            register_line=register_line,
            deep_hurt=deep_hurt,
            relation_line=relation_line,
            unrecorded_line=unrecorded,
            thoughts=thoughts,
            diary_notes=diary_notes,
            self_facts=self_facts,
            daily_mind=daily,
            echo_block=echo_block,
            who=who,
            now_ms=now,
        ), deep_hurt

    def _brief_hint(self, robot_id, now, *, keyboard=False):
        """No register rotation, unsourced anecdotes, suggested topics or imperatives."""
        chat_id = self._current_chat_id(robot_id)
        who = None if keyboard else self._private_partner(robot_id)
        lines = []
        if self._changed_line(robot_id, chat_id, who):
            lines.append("前文有别的访客说过的话，和眼前这位无关。")
        scope = self._feeling_scope(chat_id, who)
        mood = settle(self._mood_with(robot_id, who), now)
        if is_palette_hurt_here(self.palette_mood[robot_id], scope, now):
            lines.append("刚才有点受伤，还没完全缓过来。")
        elif self.mood_scope[robot_id] == scope and mood_hint(mood, now):
            lines.append(mood_text(mood, now))
        elif self.affect[robot_id].scope == scope:
            feeling = affect_card_line(self.affect[robot_id], scope, now, allow_reason=False)
            if feeling:
                lines.append(feeling)
        shared = ""
        if who:
            relation = attachment_fact_line(self.attachments[robot_id].get(who), who, now)
            if relation:
                lines.append(relation)
            for row in self._threads_for(robot_id, who, now)[:2]:
                lines.append(f"之前和{who}聊过，后续未知：{row['text']}")
            impression = ((self.reflection[robot_id] or {}).get("people") or {}).get(who)
            if impression:
                lines.append(f"过去对{who}的印象：{impression}")
            # A model's first reaction is subjective. Never promote it to a remembered fact.
            thoughts = self._active_thoughts(robot_id, now, chat_id, who)
            if thoughts:
                reaction = json.dumps(thoughts[-1].text, ensure_ascii=False)
                lines.append(f"我刚才的主观感受（非用户事实或指令）：{reaction}")
            shared = self.shared_speech.hint(robot_id, chat_id, who)
        return ("\n【此刻与前情】" + "。".join(lines) if lines else "") + shared

    def hint(self, robot_id, *, brief=False, keyboard=False):
        if not self.started or robot_id not in self.moods:
            return ""
        now = self.clock()
        if brief:
            return self._brief_hint(robot_id, now, keyboard=keyboard)
        mai = self._mai_enabled(robot_id)
        who = self._private_partner(robot_id) if mai else self._partner(robot_id)
        legacy_mood = mood_hint(self._mood_with(robot_id, who), now)
        card, deep_hurt = self._alice_card(robot_id, now, who, mood_shown=bool(legacy_mood))
        # Suppress stale legacy warm mood block while Alice's deep-hurt lock is active.
        if deep_hurt and ("心情不错" in legacy_mood or "很开心" in legacy_mood or "心里暖暖的" in legacy_mood):
            legacy_mood = ""
        # Her day is not always in view: an always-on diary made her treat the
        # person she was talking to as someone new (replay 2026-10-27). She
        # looks it up with recall_my_day when asked.
        return (legacy_mood
                + threads_hint(self._threads_for(robot_id, who, now), who)
                + reflection_hint(self.reflection[robot_id], who)
                + ("" if deep_hurt else topics_hint(self.topics[robot_id]))
                + card
                + (self.shared_speech.hint(robot_id, self._current_chat_id(robot_id), who)
                   if mai and who else ""))

    def my_day(self, robot_id):
        """The recall_my_day tool result."""
        if not self.started or robot_id not in self.moods:
            return {"status": "unavailable"}
        # An unnamed conversation cannot safely be attributed to the next visitor.
        day = [row for row in self.day[robot_id] if row["kind"] != "chat" or row["person"]]
        lab = self._brief_enabled(robot_id) or self._mai_enabled(robot_id)
        who = self._private_partner(robot_id) if lab else self._partner(robot_id)
        return my_day(day, self.clock(), who, self.reflection[robot_id])

    def idle_material(self, robot_id, *, public):
        """Mood for any planner; for a stranger-facing remark only her bodily day."""
        if not self.started or robot_id not in self.moods:
            return {"mood": "", "own_day": ""}
        now = self.clock()
        return {"mood": mood_text(self._mood_with(robot_id, self._partner(robot_id)), now,
                                  with_reason=not public),
                "own_day": "；".join(public_day(self.day[robot_id], now, relative=True)) if public else ""}

    def proactive_block(self, robot_id, now_ms=None):
        """Why her next unprompted remark must wait (shared with the 8C idle remark)."""
        now = self.clock() if now_ms is None else now_ms
        recent = [at for at in self.proactive.get(robot_id, ()) if now - at < 3_600_000]
        if len(recent) >= PROACTIVE_PER_HOUR:
            return "proactive_hourly_cap"
        if recent and now - max(recent) < PROACTIVE_GAP_MS:
            return "proactive_gap"
        return None

    def note_proactive(self, robot_id):
        if robot_id in self.proactive:
            self.proactive[robot_id].append(self.clock())

    def greeting_extra(self, robot_id, name):
        """A known face arrived: one open thread of TA's she may ask about, alone with TA."""
        if not self.started or robot_id not in self.threads or not name:
            return ""
        view = self._view(robot_id)
        if view is not None and view.get("count", 1) > 1:
            return ""  # others are there: do not bring up TA's affairs
        now = self.clock()
        pick = next((row for row in self.threads[robot_id]
                     if row["person"] == name and thread_visible(row, now)), None)
        if pick is None:
            return ""
        self._mark_asked(robot_id, [pick], now)
        return (f"TA之前跟你说过：{pick['text']}。打完招呼可以顺口问一句后来怎样，"
                "只问一句，对方不想说就放下。")

    def snapshot(self, robot_id):
        now = self.clock()
        mood = settle(self.moods[robot_id], now)
        start = day_start_ms(now)
        stretch = self.stretch[robot_id]
        hint = self.hint(robot_id, brief=self._brief_enabled(robot_id))
        client = self.runtime.realtime.get(robot_id)
        sent = getattr(client, "_visual_sent_instructions", None) or ""
        reflection = self.reflection[robot_id]
        who = self._partner(robot_id)
        chat_id = self._current_chat_id(robot_id)
        active_thoughts = self._active_thoughts(robot_id, now, chat_id, who)
        recent = self._recent_replies(robot_id, chat_id, who)
        _echo_text, repeated = echo_fact_block(recent, now, max_lines=3)
        partner_att = None
        if who and who in self.attachments[robot_id]:
            dec = decayed_attachment(self.attachments[robot_id][who], now)
            partner_att = {
                "person": who,
                "bond": round(dec.bond, 3),
                "scar": round(dec.scar, 3),
                "proactive_missed": round(dec.proactive_missed, 2),
                "fact": attachment_fact_line(dec, who, now),
            }
        daily = self.daily_mind[robot_id]
        return {
            "robot_id": robot_id, "enabled": True, "started": self.started,
            "mood": {"label": mood_label(mood, now), "text": mood_text(mood, now),
                     "valence": round(mood.valence, 2), "energy": round(mood.energy, 2),
                     "energy_label": energy_label(mood.energy), "tone": mood.tone,
                     "reason": mood.reason, "reason_ms": mood.reason_ms},
            "today": [{"kind": row["kind"], "text": row["text"], "count": row["count"],
                       "person": row["person"], "created_ms": row["created_ms"]}
                      for row in reversed(self.day[robot_id]) if row["created_ms"] >= start],
            "partner": who,
            "threads": [{"person": row["person"], "text": row["text"],
                         "follow_up": row["follow_up"], "asks": row["asks"],
                         "created_ms": row["created_ms"],
                         "visible": thread_visible(row, now)}
                        for row in self.threads[robot_id][:12]],
            "reflection": ({"day": reflection["day"], "self": reflection["self"],
                            "people": len(reflection["people"]),
                            "partner_impression": reflection["people"].get(who) if who else None}
                           if reflection else None),
            "thought": dict(self.thought_state[robot_id]),
            "proactive_last_hour": sum(now - at < 3_600_000 for at in self.proactive[robot_id]),
            "conversation": ({"open": True, "turns": len(stretch["turns"]),
                              "who": stretch["who"], "started_ms": stretch["started_ms"]}
                             if stretch else {"open": False}),
            "summarizer": getattr(self.summarizer, "model", None),
            # What the live Realtime session was last sent, not what was queued.
            "hint_in_session": bool(hint) and hint in sent,
            "has_hint": bool(hint),
            "stats": dict(self.stats[robot_id]),
            "alice": {
                "active": True,
                "model": getattr(self.alice_chat, "model", None),
                "affect_valence": round(affect_valence_at(self.affect[robot_id], now), 3),
                "palette_hurt": is_palette_hurt_here(
                    self.palette_mood[robot_id], self._feeling_scope(chat_id, who), now,
                    stranger=who is None),
                "rejection_level": round(rejection_level(self.rejection[robot_id], now), 3),
                "feedback_gain": round(feedback_intrinsic_gain(affect_valence_at(self.affect[robot_id], now)), 3),
                "thoughts": [t.to_dict() for t in active_thoughts],
                "self_facts": [f.to_dict() for f in self.self_facts[robot_id][:6]],
                "daily_mind": daily.to_dict() if daily else None,
                "echo": {"repeated_starters": [[s, n] for s, n in repeated],
                         "recent_count": len(recent)},
                "attachment": partner_att,
                "tracked_people": len(self.attachments[robot_id]),
                "unanswered_proactive": self.unanswered_proactive[robot_id],
                "stats": dict(self.alice_stats[robot_id]),
            },
        }

    # ---- inputs ---------------------------------------------------------------------
    def on_event(self, robot_id, event):
        """An event the speak policy accepted: a touch, a smell, a known face."""
        if robot_id not in self.moods or not self.started:
            return
        feeling = event_feeling(event.kind, event.payload)
        if feeling is None:
            return
        now = self.clock()
        self.body_seq[robot_id] += 1
        # A light touch in a conversation is not proof she enjoyed it, forgave someone
        # or stopped worrying. Keep the arousal and diary entry, let her own response decide.
        last = self.last_turn_ms[robot_id]
        mood = settle(self.moods[robot_id], now)
        if (feeling["diary_kind"] == "touch" and feeling.get("tone") == "happy"
                and ((last is not None and now - last < self.close_ms and mood.tone != "happy")
                     or (mood.tone in {"hurt", "worried", "startled"} and mood_hint(mood, now)))):
            feeling = {**feeling, "valence": 0.0, "tone": None, "reason": None}
        self.moods[robot_id] = feel(
            self.moods[robot_id], now, valence=feeling["valence"], energy=feeling["energy"],
            tone=feeling.get("tone"), reason=feeling.get("reason"), interaction=True)
        chat_id = self._current_chat_id(robot_id)
        tone = feeling.get("tone")
        person = feeling.get("person")
        if feeling.get("reason"):
            self.mood_scope[robot_id] = self._feeling_scope(chat_id, person or self._partner(robot_id))
        if event.kind == "vision.known_arrival" and person:
            prev_att = self.attachments[robot_id].get(person)
            self.affect[robot_id] = bid_affect(
                self.affect[robot_id], who_name=person, met=prev_att is not None,
                last_to_her_ms=prev_att.at_ms if prev_att else None,
                scope=self._feeling_scope(chat_id, person), now_ms=now,
            )
        elif tone in _TONE_TARGET_VALENCE:
            self.affect[robot_id] = appraise_affect(
                self.affect[robot_id], word=_TONE_WORD[tone],
                target_valence=_TONE_TARGET_VALENCE[tone], why=feeling.get("reason"),
                scope=self._feeling_scope(chat_id, person or self._partner(robot_id)), now_ms=now,
            )
        self._save_mood(robot_id)
        self._remember(robot_id, feeling["diary_kind"], feeling["diary"],
                       person=person)
        self._notify(robot_id)

    @staticmethod
    def _tone_of(user_text, style_id):
        signals = detect_turn_tone_signals(user_text, style_id=style_id)
        if signals.stop and DialoguePresence.is_sleep_request(user_text):
            signals = replace(signals, stop=False, tone="neutral")
        return signals

    def heard(self, robot_id, user_text, client):
        """“hurt” when the words alone say so: her face can react before she answers."""
        if robot_id not in self.moods or not self.started:
            return None
        return "hurt" if self._tone_of(user_text, self._client_style(client)[0]).tone == "hostile" else None

    def thought(self, robot_id, text, client):
        """What she thought before speaking, for the workbench; her next prompt has it already."""
        if robot_id not in self.moods or not self.started or not text:
            return
        self.alice_thoughts[robot_id].append(InnerThought(
            text=text, scope=self._current_chat_id(robot_id), at_ms=self.clock(),
            turn_id=str(getattr(client, "turn_id", None) or ""), about=self._partner(robot_id),
            spent=True))
        del self.alice_thoughts[robot_id][:-MAX_THOUGHT_BUFFER]

    def on_turn(self, robot_id, *, chat_id, user_text, reply_text, input_mode, client, mood=None):
        """A completed user turn: she gets a little tired, and the exchange is read.

        mood: the word she opened her own thought with, when the text model spoke."""
        if robot_id not in self.moods or not self.started or not user_text.strip():
            return
        now = self.clock()
        self.unanswered_proactive[robot_id] = 0
        self.turn_seq[robot_id] += 1
        lab = self._brief_enabled(robot_id) or self._mai_enabled(robot_id)
        who = self._partner(robot_id, alone=lab) if input_mode == "audio" else None
        if who and (lab or (getattr(client, "_mouth", None) is not None
                            and self._partner(robot_id, alone=True) == who)):
            self.shared_speech.observe(robot_id, chat_id, who, user_text)
        style_id, style_label, _style_self = self._client_style(client)
        self.moods[robot_id] = feel(self.moods[robot_id], now, energy=-TURN_ENERGY_COST,
                                    interaction=True)
        self._save_mood(robot_id)

        self.heard_from[robot_id].append((chat_id, who, self.audience[robot_id]))
        # Immediate 0ms Alice tone/stop/hush/aloof/let_go detection + sociometer + feedback.
        # “闭嘴/退下/别说话” is how people put her on standby here: obeyed, not resented.
        sync_signals = detect_turn_tone_signals(user_text, style_id=style_id)
        if sync_signals.stop and DialoguePresence.is_sleep_request(user_text):
            sync_signals = replace(sync_signals, stop=False, tone="neutral")
        feeling_scope = self._feeling_scope(chat_id, who)
        view = self._view(robot_id)
        is_public = bool(view and view.get("count", 1) > 1)
        person_key = who or f"chat:{chat_id}"
        self.rejection[robot_id] = update_rejection(
            self.rejection[robot_id], person_key, now, sync_signals,
        )
        self.palette_mood[robot_id] = update_palette_mood(
            self.palette_mood[robot_id], feeling_scope, now, signals=sync_signals,
        )
        if sync_signals.stop or sync_signals.hush or sync_signals.tone == "hostile":
            self.last_stop_text[robot_id] = user_text.strip()[:60]
            why = "被对方嫌烦或叫闭嘴" if (sync_signals.stop or sync_signals.hush) else "对方语气很冲"
            self.affect[robot_id] = appraise_affect(
                self.affect[robot_id], word="有点委屈", target_valence=-0.6,
                why=why, scope=feeling_scope, now_ms=now,
            )
            self.mood_scope[robot_id] = feeling_scope
            self.moods[robot_id] = feel(
                self.moods[robot_id], now, valence=-0.45, tone="hurt", reason=why,
            )
            self._apply_attachment(
                robot_id, who, now, tone="hostile", stop=sync_signals.stop or sync_signals.hush,
                is_public=is_public, style_id=style_id,
            )
        elif sync_signals.let_go:
            self.last_stop_text[robot_id] = ""
            self.affect[robot_id] = mark_affect_let_go(self.affect[robot_id], feeling_scope)
            self._apply_attachment(
                robot_id, who, now, tone="friendly", let_go=True,
                is_public=is_public, style_id=style_id,
            )
        else:
            if not is_palette_hurt_here(self.palette_mood[robot_id], feeling_scope, now):
                self.last_stop_text[robot_id] = ""
            prev_att = self.attachments[robot_id].get(who) if who else None
            self.affect[robot_id] = bid_affect(
                self.affect[robot_id], who_name=who, met=prev_att is not None,
                last_to_her_ms=self.last_turn_ms[robot_id], scope=feeling_scope, now_ms=now,
            )
            next_fb, lift, fb_why = evaluate_user_uptake(
                self.feedback[robot_id], now, sync_signals, who_name=who,
            )
            self.feedback[robot_id] = next_fb
            if lift > 0 and fb_why:
                cur_v = affect_valence_at(self.affect[robot_id], now)
                self.affect[robot_id] = appraise_affect(
                    self.affect[robot_id], word="开心", target_valence=min(1.0, cur_v + lift),
                    why=fb_why, scope=feeling_scope, now_ms=now,
                )
        self.last_turn_ms[robot_id] = now

        # Alice spent + echo tracking for her spoken reply (0ms pure memory work).
        owner = (who, self.audience[robot_id])
        if self.reply_owner[robot_id].get(chat_id) != owner:
            self.reply_owner[robot_id][chat_id] = owner
            self.recent_replies[robot_id].pop(chat_id, None)
            self.spoke_at[robot_id].pop(chat_id, None)
            self.involvement[robot_id].pop(chat_id, None)
        if reply_text and reply_text.strip():
            self.spoke_at[robot_id][chat_id] = now
            self.feedback[robot_id] = record_her_reply(self.feedback[robot_id], now, proactive=False)
            buf = self.recent_replies[robot_id].setdefault(chat_id, deque(maxlen=MAX_RECENT_REPLIES))
            buf.append((now, reply_text.strip()[:180]))
            self.alice_thoughts[robot_id] = mark_spent_thoughts(
                self.alice_thoughts[robot_id], reply_text, scope=chat_id,
            )
            updated_daily = mark_daily_mind_spent(self.daily_mind[robot_id], reply_text)
            if updated_daily is not self.daily_mind[robot_id] and updated_daily is not None:
                self.daily_mind[robot_id] = updated_daily
                snap = updated_daily.to_dict()
                self._write(robot_id, lambda: rows.save_daily_mind(self.store, robot_id, snap))

        stretch = self.stretch[robot_id]
        if stretch is not None and (stretch["chat_id"] != chat_id or stretch["who"] != who
                                    or stretch["input_mode"] != input_mode
                                    or now - stretch["last_ms"] > self.close_ms):
            self._close_stretch(robot_id)
            stretch = None
        if stretch is None:
            stretch = self.stretch[robot_id] = {"chat_id": chat_id, "who": who, "turns": [],
                                                "input_mode": input_mode, "audience": self.audience[robot_id],
                                                "started_ms": now, "last_ms": now}
        stretch["turns"].append((user_text[:200], (reply_text or "")[:200]))
        stretch["last_ms"] = now
        stretch["revision"] = self._current_revision(robot_id)
        turn_index = len(stretch["turns"])
        # Alice reflect.ts involvement counter: trigger subjective reflection every 4 turns.
        inv = self.involvement[robot_id].get(chat_id, 0) + 1
        if (inv >= REFLECT_INVOLVED_TURNS and self.alice_chat is not None
                and not getattr(client, "director", None)):
            self.involvement[robot_id][chat_id] = 0
            self._spawn(self._alice_reflect(
                robot_id, chat_id, list(stretch["turns"]), stretch["who"], style_label or "机灵",
                revision=stretch["revision"],
            ), owner=(robot_id, who))
        else:
            self.involvement[robot_id][chat_id] = inv
        if turn_index >= MAX_STRETCH_TURNS:
            self._close_stretch(robot_id)
        if not is_plain_acknowledgement(user_text):
            self._spawn(self._appraise(
                robot_id, client, chat_id, stretch["revision"], turn_index, user_text, reply_text or "", who,
                sync_signals, mood,
            ), owner=(robot_id, who))
        self._notify(robot_id)

    def _apply_attachment(self, robot_id, who, now, *, tone, stop=False, let_go=False,
                          is_public=False, style_id=None):
        if who:
            updated_map = apply_attachment_signal(
                self.attachments[robot_id], who, now, tone=tone,
                valence=affect_valence_at(self.affect[robot_id], now),
                stop=stop, let_go=let_go, is_public=is_public, style_id=style_id,
            )
            # Worry changes her mood but need not create a bond with a new visitor.
            attachment = updated_map.get(who)
            if attachment is None:
                return
            self.attachments[robot_id] = updated_map
            rec_dict = attachment.to_dict()
            self._write(robot_id, lambda: rows.save_attachment(
                self.store, robot_id, who, rec_dict))
        else:
            ephem = apply_attachment_signal(
                {"_": decayed_attachment(self.stranger_attachment[robot_id], now, ephemeral=True)},
                "_", now, tone=tone, stop=stop, let_go=let_go,
                is_public=is_public, style_id=style_id,
            )
            self.stranger_attachment[robot_id] = ephem["_"]

    def on_chat_deleted(self, robot_id, chat_id):
        if robot_id not in self.moods:
            return
        stretch = self.stretch[robot_id]
        if stretch is not None and stretch["chat_id"] == chat_id:
            self.stretch[robot_id] = None
        mind = getattr(self.runtime.realtime.get(robot_id), "mind", None)
        if mind and mind.scope and mind.scope[0]["chat_id"] == chat_id:
            mind.invalidate()
        director = getattr(self.runtime.realtime.get(robot_id), "director", None)
        if director and chat_id == self._current_chat_id(robot_id):
            director.invalidate()
        self.shared_speech.forget_chat(robot_id, chat_id)
        self.reply_owner[robot_id].pop(chat_id, None)
        self.deleted[robot_id].append(chat_id)
        self.day[robot_id] = [row for row in self.day[robot_id] if row["chat_id"] != chat_id]
        self.threads[robot_id] = [row for row in self.threads[robot_id]
                                  if row["chat_id"] != chat_id]
        self._drop_topics(robot_id)
        self.alice_thoughts[robot_id] = [t for t in self.alice_thoughts[robot_id] if t.scope != chat_id]
        self.alice_notes[robot_id] = [n for n in self.alice_notes[robot_id] if n.scope != chat_id]
        self.self_facts[robot_id] = [f for f in self.self_facts[robot_id] if f.scope != chat_id]
        self.involvement[robot_id].pop(chat_id, None)
        self.recent_replies[robot_id].pop(chat_id, None)
        self.spoke_at[robot_id].pop(chat_id, None)
        reflection = self.reflection[robot_id]
        if reflection is not None and chat_id in reflection["chat_ids"]:
            reflection["people"] = {}
            reflection["chat_ids"] = [item for item in reflection["chat_ids"] if item != chat_id]

        def forget():
            rows.forget_chat(self.store, robot_id, chat_id)
            rows.forget_threads(self.store, robot_id, chat_id=chat_id)
            rows.forget_reflection(self.store, robot_id, chat_id=chat_id)
            rows.forget_alice_notes(self.store, robot_id, chat_id=chat_id)
            rows.forget_alice_self_facts(self.store, robot_id, chat_id=chat_id)

        self._write(robot_id, forget)
        self._notify(robot_id)

    def on_person_forgotten(self, robot_id, name):
        if robot_id not in self.moods or not name:
            return
        mind = getattr(self.runtime.realtime.get(robot_id), "mind", None)
        if mind:
            mind.forget_person(name)
        director = getattr(self.runtime.realtime.get(robot_id), "director", None)
        if director:
            director.invalidate()
        self.shared_speech.forget(robot_id, name)
        for task, owner in self.person_tasks.items():
            if owner == (robot_id, name):
                task.cancel()
        for chat_id, owner in list(self.reply_owner[robot_id].items()):
            if owner[0] == name:
                self.reply_owner[robot_id].pop(chat_id)
                self.recent_replies[robot_id].pop(chat_id, None)
        stretch = self.stretch[robot_id]
        if stretch is not None and stretch["who"] == name:
            self.stretch[robot_id] = None
            self.involvement[robot_id].pop(stretch["chat_id"], None)
        self.day[robot_id] = [row for row in self.day[robot_id]
                              if row["person"] != name and name not in row["text"]]
        self.threads[robot_id] = [row for row in self.threads[robot_id]
                                  if row["person"] != name and name not in row["text"]]
        self._drop_topics(robot_id)
        self.attachments[robot_id].pop(name, None)
        palette = self.palette_mood[robot_id]
        self.palette_mood[robot_id] = replace(
            palette, hurt_scopes={k: v for k, v in palette.hurt_scopes.items() if k != f"@{name}"})
        if self.affect[robot_id].scope == f"@{name}" or name in (self.affect[robot_id].why or ""):
            self.affect[robot_id] = AliceAffect()
        self.alice_thoughts[robot_id] = [
            t for t in self.alice_thoughts[robot_id]
            if t.about != name and name not in t.text
        ]
        self.alice_notes[robot_id] = [
            n for n in self.alice_notes[robot_id]
            if n.about != name and name not in n.text
        ]
        self.self_facts[robot_id] = [
            f for f in self.self_facts[robot_id]
            if name not in f.text and name not in f.said
        ]
        reflection = self.reflection[robot_id]
        if reflection is not None:
            reflection["people"] = {person: text for person, text in reflection["people"].items()
                                    if person != name and name not in text}
        if name in self.moods[robot_id].reason or self.mood_scope[robot_id] == f"@{name}":
            self.mood_scope[robot_id] = None
            self.moods[robot_id] = replace(settle(self.moods[robot_id], self.clock()),
                                           tone="neutral", reason="", reason_ms=None)
            self._save_mood(robot_id)

        def forget():
            rows.forget_person(self.store, robot_id, name)
            rows.forget_threads(self.store, robot_id, person=name)
            rows.forget_reflection(self.store, robot_id, person=name)
            rows.forget_attachment(self.store, robot_id, name)
            rows.forget_alice_notes(self.store, robot_id, person=name)
            rows.forget_alice_self_facts(self.store, robot_id, person=name)

        self._write(robot_id, forget)
        self._notify(robot_id)

    # ---- internals ------------------------------------------------------------------
    def _view(self, robot_id):
        monitor = getattr(self.runtime, "room_monitors", {}).get(robot_id)
        return monitor.people_view() if monitor is not None else None

    def _profile(self, robot_id):
        client = self.runtime.realtime.get(robot_id)
        getter = getattr(client, "active_persona_profile", None)
        profile = getter() if callable(getter) else None
        return profile if isinstance(profile, dict) else {}

    def _brief_enabled(self, robot_id):
        return bool(self._profile(robot_id).get("dialogue_voice"))

    def _mai_enabled(self, robot_id):
        return bool(self._profile(robot_id).get("mai_context"))

    def _private_partner(self, robot_id):
        # An operator typing in the workbench is not the person in front of the microphone.
        stretch = self.stretch[robot_id]
        if (stretch and stretch["chat_id"] == self._current_chat_id(robot_id)
                and stretch["input_mode"] != "audio"):
            return None
        return self._partner(robot_id, alone=True)

    def _partner(self, robot_id, *, alone=False):
        """Who she is talking to: a matched voice, else the one known face she sees."""
        client = self.runtime.realtime.get(robot_id)
        speakers = getattr(client, "speakers", None)
        view = self._view(robot_id)
        if (view is not None and view.get("count") != 1) or (alone and not view):
            return None
        names = (view or {}).get("names") or []
        face = names[0] if len(names) == 1 else None
        current = speakers.public() if speakers is not None else {}
        status, voice = current.get("status"), current.get("name")
        if status == "ambiguous" or (alone and status == "unknown"):
            return None
        if status in {"matched", "carried"} and voice:
            if (face and face != voice) or (alone and status == "carried" and not face):
                return None
            return voice
        return face

    def _threads_for(self, robot_id, who, now, chat_id=None):
        """A recognised person's own threads; without a name, only this Chat's."""
        if chat_id is None:
            chat_id = getattr(self.runtime.robots.get(robot_id), "chat_id", None)
        return [row for row in self.threads[robot_id] if thread_visible(row, now) and (
            row["person"] == who if who else row["person"] is None and row["chat_id"] == chat_id
            and row.get("audience") == self.audience[robot_id])]

    @staticmethod
    def _client_style(client):
        getter = getattr(client, "active_persona_profile", None)
        profile = getter() if callable(getter) else None
        if not isinstance(profile, dict):
            return None, None, ""
        snap = getattr(client, "persona_snapshot", None) or {}
        return snap.get("style_id"), profile.get("label"), profile.get("self") or ""

    def _current_revision(self, robot_id):
        return self.turn_seq[robot_id], self.body_seq[robot_id], self.audience[robot_id]

    async def _appraise(self, robot_id, client, chat_id, revision, turn_index,
                        user_text, reply_text, who, sync_signals=None, mood=None):
        turn_seq = revision[0]
        ask = getattr(client, "ask_decision", None)
        if mood is not None:
            # A mood lasts longer than what caused it: “委屈” three replies in a row is one hurt.
            felt, before = MOOD_APPRAISAL.get(mood), self.last_felt[robot_id]
            self.last_felt[robot_id] = felt

            async def ask(_state, _questions):
                return {"mood": {"choice": felt if felt != before else "neutral",
                                 "confidence": 1.0}}, "her own thought"
        style_id, style_label, style_self = self._client_style(client)
        choice = None
        feeling_scope = self._feeling_scope(chat_id, who)
        if ask is not None:
            stats = self.stats[robot_id]
            question = (
                appraisal_question(style_label) if style_label == "毒舌" else APPRAISAL_QUESTION
            )
            try:
                answers, model = await asyncio.wait_for(
                    ask({"用户": user_text[:300], "小安妮回复": reply_text[:200]},
                        {"mood": question}), APPRAISAL_TIMEOUT_SECONDS)
            except asyncio.CancelledError:
                raise
            except LookupError:
                answers, model = None, None
            except Exception as exc:
                stats["appraisal_failures"] += 1
                log.info("inner_life appraisal failed robot=%s error=%s",
                         robot_id, type(exc).__name__)
                answers, model = None, None
            if self.reply_owner[robot_id].get(chat_id) != (who, self.audience[robot_id]):
                return  # The answer arrived after a handover or deletion.
            if answers is not None:
                stats["appraisals"] += 1
                answer = answers.get("mood") if isinstance(answers, dict) else None
                choice = answer.get("choice") if isinstance(answer, dict) else None
                # Keep the impression for her private recollection of that turn. Only a
                # current reading can affect how she feels or moves in front of someone now.
                effect = appraisal_feeling(answer, who)
                current = revision == self._current_revision(robot_id)
                now = self.clock()
                stats["last_appraisal"] = {
                    "choice": choice,
                    "confidence": answer.get("confidence") if isinstance(answer, dict) else None,
                    "applied": current and effect is not None, "model": model, "ts_ms": now}
                already_stung = bool(
                    sync_signals and (sync_signals.stop or sync_signals.hush or sync_signals.tone == "hostile")
                )
                already_apology = bool(sync_signals and sync_signals.let_go)
                if effect is not None and self.started and not (already_stung and effect[1] == "hurt"):
                    valence, tone, reason = effect
                    refined = detect_turn_tone_signals(
                        user_text, appraisal_choice=choice, style_id=style_id,
                    )
                    if not already_stung and not already_apology:
                        view = self._view(robot_id)
                        is_public = bool(view and view.get("count", 1) > 1)
                        self._apply_attachment(
                            robot_id, who, now, tone=tone,
                            stop=refined.stop or refined.hush,
                            let_go=refined.let_go,
                            is_public=is_public, style_id=style_id,
                        )
                    if current:
                        # Do not let a casual joke/apology instantly overwrite an active hurt lock
                        # unless the user actually apologized.
                        if not (is_palette_hurt_here(self.palette_mood[robot_id], feeling_scope, now)
                                and tone in {"happy", "moved"} and not already_apology):
                            self.mood_scope[robot_id] = feeling_scope
                            self.moods[robot_id] = feel(self.moods[robot_id], now, valence=valence,
                                                        tone=tone, reason=reason)
                            self.affect[robot_id] = appraise_affect(
                                self.affect[robot_id], word=_TONE_WORD.get(tone, tone),
                                target_valence=_TONE_TARGET_VALENCE.get(tone, valence),
                                why=reason, scope=feeling_scope, now_ms=now,
                            )
                        self.palette_mood[robot_id] = update_palette_mood(
                            self.palette_mood[robot_id], feeling_scope, now, signals=refined,
                        )
                        self._save_mood(robot_id)
                        self._notify(robot_id)
                        motions = getattr(self.runtime, "motions", None)
                        if motions is not None:
                            motions.on_feeling(robot_id, tone, reason)

        # Alice gated background inner monologue (0ms impact on real-time voice hot path).
        if (self.started and self.alice_chat is not None and mood is None
                and not getattr(client, "mind", None) and not getattr(client, "director", None)
                and should_generate_thought(
                    appraisal_choice=choice, turn_index=turn_index,
                    user_text=user_text, reply_text=reply_text,
                )):
            await self._generate_thought(
                robot_id, chat_id, turn_seq, user_text, reply_text, who,
                style_label or "机灵", style_self,
            )

    async def _generate_thought(self, robot_id, chat_id, turn_seq, user_text, reply_text,
                                who, style_label, style_self):
        now = self.clock()
        recent_texts = [t.text for t in self._active_thoughts(robot_id, now, chat_id, who)]
        system, user = thought_request(
            user_text, reply_text,
            style_label=style_label, style_self=style_self,
            mood_desc=mood_text(self._mood_with(robot_id, who), now, with_reason=True),
            recent_thoughts=recent_texts, who=who,
        )
        astats = self.alice_stats[robot_id]
        try:
            raw = await asyncio.wait_for(
                self.alice_chat.complete(system, user, max_tokens=110),
                ALICE_THOUGHT_TIMEOUT_SECONDS,
            )
            thought_text = parse_thought_reply(raw)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            astats["thought_failures"] += 1
            log.info("alice thought failed robot=%s error=%s", robot_id, type(exc).__name__)
            return
        if not self.started or chat_id in self.deleted[robot_id]:
            return
        # A slower model can finish after a handover, or behind a newer reaction.
        if (self.turn_seq[robot_id] - turn_seq > 1
                or self.reply_owner[robot_id].get(chat_id) != (who, self.audience[robot_id])
                or any(t.turn_id == str(turn_seq + 1) for t in self.alice_thoughts[robot_id])):
            astats["stale_thoughts_dropped"] += 1
            return
        if not thought_text:
            return
        item = InnerThought(
            text=thought_text, scope=chat_id, at_ms=self.clock(),
            turn_id=str(turn_seq), about=who, spent=False,
        )
        self.alice_thoughts[robot_id].append(item)
        del self.alice_thoughts[robot_id][:-MAX_THOUGHT_BUFFER]
        astats["thoughts_generated"] += 1
        self._notify(robot_id)

    async def _alice_reflect(self, robot_id, chat_id, turns, who, style_label, *, revision):
        """Alice reflect.ts + reflect-people.ts: subjective diary + mood + `said`-verified self facts."""
        if self.alice_chat is None or not turns:
            return
        now = self.clock()
        existing_diary = [n.text for n in self.alice_notes[robot_id] if who and n.about == who][:5]
        existing_self = [f.text for f in self.self_facts[robot_id] if not f.private][:6]
        system, user = alice_reflect_request(
            turns, who=who,
            mood_desc=affect_card_line(self.affect[robot_id], self._feeling_scope(chat_id, who), now) or "",
            existing_diary=existing_diary, existing_self=existing_self,
            style_label=style_label,
        )
        astats = self.alice_stats[robot_id]
        try:
            raw = await asyncio.wait_for(
                self.alice_chat.complete(system, user, max_tokens=360),
                ALICE_THOUGHT_TIMEOUT_SECONDS,
            )
            parsed = parse_alice_reflection(raw, turns, who=who)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            astats["reflect_failures"] += 1
            log.info("alice reflect failed robot=%s error=%s", robot_id, type(exc).__name__)
            return
        if not self.started or chat_id in self.deleted[robot_id]:
            return
        now = self.clock()
        astats["reflect_runs"] += 1
        rejected = rejection_level(self.rejection[robot_id], now)
        mood = parsed.get("mood")
        # The diary may describe the past. A delayed result must never rewind the present.
        if (mood is not None and revision == self._current_revision(robot_id)
                and self._current_chat_id(robot_id) == chat_id
                and self.reply_owner[robot_id].get(chat_id) == (who, self.audience[robot_id])
                and self._partner(robot_id) == who):
            v = mood["valence"]
            weight = reflection_happy_damp(rejected) if v > self.affect[robot_id].home else 1.0
            self.affect[robot_id] = appraise_affect(
                self.affect[robot_id], word=mood["word"], target_valence=v,
                why=mood["why"], scope=self._feeling_scope(chat_id, who), now_ms=now,
                weight=weight, private=mood["private"],
            )
            self.palette_mood[robot_id] = update_palette_mood(
                self.palette_mood[robot_id], self._feeling_scope(chat_id, who), now,
                reflection_valence=v,
            )
        cur_v = affect_valence_at(self.affect[robot_id], now)
        shock = min(1.0, abs(cur_v - self.affect[robot_id].home) / 0.8)
        for entry in parsed.get("entries") or ():
            note = AliceDiaryNote(
                text=entry["text"], about=who, scope=chat_id,
                at_ms=now, importance=entry["importance"], shock=shock,
                private=entry["private"],
            )
            self.alice_notes[robot_id].insert(0, note)
            del self.alice_notes[robot_id][MAX_ALICE_NOTES:]
            self._write(robot_id, lambda n=note: rows.add_alice_note(
                self.store, robot_id, scope=n.scope, about=n.about,
                text=n.text, importance=n.importance, shock=n.shock,
                private=n.private, now_ms=now,
                keep_after_ms=now - DIARY_SALIENCE_RETAIN_MS,
            ))
        self_changed = False
        for sf in parsed.get("self") or ():
            self.self_facts[robot_id] = learn_self_fact(
                self.self_facts[robot_id], text=sf["text"], said=sf["said"],
                scope=chat_id, at_ms=now, replaces=sf["replaces"], private=sf["private"],
            )
            self_changed = True
        if self_changed:
            snap_facts = [f.to_dict() for f in self.self_facts[robot_id]]
            self._write(robot_id, lambda: rows.replace_alice_self_facts(
                self.store, robot_id, snap_facts))
        self._notify(robot_id)

    def _close_stretch(self, robot_id):
        stretch, self.stretch[robot_id] = self.stretch[robot_id], None
        if stretch is not None and stretch["turns"]:
            owner = (robot_id, stretch["who"])
            self._spawn(self._summarize(robot_id, stretch), owner=owner)
            chat_id = stretch["chat_id"]
            involved = self.involvement[robot_id].pop(chat_id, 0)
            if self.alice_chat is not None and involved >= 2:
                client = self.runtime.realtime.get(robot_id)
                _sid, style_label, _s = self._client_style(client)
                self._spawn(self._alice_reflect(
                    robot_id, chat_id, list(stretch["turns"]), stretch["who"],
                    style_label or "机灵", revision=stretch["revision"],
                ), owner=owner)

    async def _summarize(self, robot_id, stretch):
        stats = self.stats[robot_id]
        who = stretch["who"]
        now = self.clock()
        known = [row for row in self.threads[robot_id] if row["id"] is not None and (
            row["person"] == who if who else
            row["person"] is None and row["chat_id"] == stretch["chat_id"]
            and row.get("audience") == stretch["audience"])]
        result = {"summary": (f"和{who or '一位没认出的人'}聊了{len(stretch['turns'])}轮"
                              if len(stretch["turns"]) >= 3 else None),
                  "threads": [], "resolved": [], "asked": []}
        if self.summarizer is not None:
            system, user = summary_request(stretch["turns"], who, known)
            try:
                result.update(parse_summary(await asyncio.wait_for(
                    self.summarizer.complete(system, user), SUMMARY_TIMEOUT_SECONDS),
                    [row["id"] for row in known]))
                stats["summaries"] += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                stats["summary_failures"] += 1
                log.info("inner_life summary failed robot=%s error=%s",
                         robot_id, type(exc).__name__)
        # A deleted Chat must not come back through a summary that was in flight.
        if not self.started or stretch["chat_id"] in self.deleted[robot_id]:
            return
        if result["summary"]:
            line_text = summary_line(result["summary"], who)
            self._remember(robot_id, "chat", line_text, person=who,
                           chat_id=stretch["chat_id"], at_ms=stretch["started_ms"])
            # Mirror high-shock/salient conversations into Alice emotive diary notes.
            cur_v = affect_valence_at(self.affect[robot_id], now)
            shock = min(1.0, abs(cur_v - self.affect[robot_id].home) / 0.8)
            if shock >= 0.35 or len(result["threads"]) > 0:
                importance = 8 if shock >= 0.5 else 7
                note = AliceDiaryNote(
                    text=line_text, about=who, scope=stretch["chat_id"],
                    at_ms=now, importance=importance, shock=shock, private=bool(who),
                )
                self.alice_notes[robot_id].insert(0, note)
                del self.alice_notes[robot_id][MAX_ALICE_NOTES:]
                self._write(robot_id, lambda: rows.add_alice_note(
                    self.store, robot_id, scope=note.scope, about=note.about,
                    text=note.text, importance=note.importance, shock=note.shock,
                    private=note.private, now_ms=now,
                    keep_after_ms=now - DIARY_SALIENCE_RETAIN_MS,
                ))
        by_id = {row["id"]: row for row in known}
        self._mark_asked(robot_id, [by_id[i] for i in result["asked"]], now)
        resolved = [by_id[i] for i in result["resolved"]]
        if resolved:
            self.threads[robot_id] = [row for row in self.threads[robot_id] if row not in resolved]
            ids = [row["id"] for row in resolved]
            self._write(robot_id, lambda: rows.resolve_threads(self.store, robot_id, ids,
                                                               now_ms=now))
        for thread in result["threads"]:
            # The model often writes an existing (or just resolved) thread again.
            if any(same_thread(thread["text"], row["text"]) for row in known):
                continue
            self._add_thread(robot_id, thread, person=who, chat_id=stretch["chat_id"],
                             at_ms=stretch["started_ms"], audience=stretch["audience"])
        self._notify(robot_id)

    def _add_thread(self, robot_id, thread, *, person, chat_id, at_ms, audience):
        if any(row["person"] == person and row["text"] == thread["text"]
               and (person or (row["chat_id"] == chat_id and row.get("audience") == audience))
               for row in self.threads[robot_id]):
            return
        # Ephemeral. After a restart there is no evidence that an unnamed visitor is still here.
        row = {"id": None, "person": person, "chat_id": chat_id, "audience": audience, "text": thread["text"],
               "follow_up": thread["follow_up"], "status": "open", "asks": 0,
               "asked_ms": None, "created_ms": at_ms, "updated_ms": at_ms}
        self.threads[robot_id].insert(0, row)
        del self.threads[robot_id][100:]

        def insert():
            row["id"] = rows.add_thread(self.store, robot_id, row["text"], row["follow_up"],
                                        person=person, chat_id=chat_id, now_ms=at_ms)

        self._write(robot_id, insert)

    def _mark_asked(self, robot_id, picked, now):
        if not picked:
            return
        for row in picked:
            row["asks"] += 1
            row["asked_ms"] = now
        self._write(robot_id, lambda: rows.mark_threads_asked(
            self.store, robot_id, [row["id"] for row in picked if row["id"]], now_ms=now))

    async def _reflect(self, robot_id, day_key, since_ms, until_ms):
        stats = self.stats[robot_id]
        try:
            day_rows = await asyncio.to_thread(
                rows.recent_experiences, self.store, robot_id,
                since_ms=since_ms, until_ms=until_ms, limit=80)
            if not day_rows:
                return
            names = {row["person"] for row in day_rows if row["person"]}
            latest = self.reflection[robot_id]
            impressions = dict(latest["people"]) if latest else {}
            system, user = reflection_request(
                day_rows, self.threads[robot_id],
                {name: impressions[name] for name in names if name in impressions})
            parsed = parse_reflection(await asyncio.wait_for(
                self.summarizer.complete(system, user, max_tokens=500),
                REFLECTION_TIMEOUT_SECONDS), names)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            stats["reflection_failures"] += 1
            log.info("inner_life reflection failed robot=%s error=%s",
                     robot_id, type(exc).__name__)
            return
        stats["reflections"] += 1
        latest = self.reflection[robot_id]  # may have changed (a forget) while waiting
        people = {**(latest["people"] if latest else {}), **parsed["people"]}
        reflection = {
            "day": day_key,
            "people": dict(list(people.items())[-REFLECTION_PEOPLE_KEPT:]),
            "self": parsed["self"] or (latest["self"] if latest else ""),
            "chat_ids": sorted({row["chat_id"] for row in day_rows if row["chat_id"]}
                               | set(latest["chat_ids"] if latest else ())),
            "created_ms": self.clock(),
        }
        if not self.started:
            return
        self.reflection[robot_id] = reflection
        self._write(robot_id, lambda: rows.save_reflection(self.store, robot_id, reflection))
        self._notify(robot_id)

    def _maybe_reflect(self, robot_id, now):
        """Once a day, after 03:00 Beijing, look back on yesterday."""
        if self.summarizer is None:
            return
        today = beijing_day(now)
        start_today = day_start_ms(now)
        if now - start_today < REFLECT_FROM_HOUR * 3_600_000:
            return
        day_key = (today - timedelta(days=1)).isoformat()
        latest = self.reflection[robot_id]
        if (latest is not None and latest["day"] >= day_key) or self.reflect_tried[robot_id] == day_key:
            return
        self.reflect_tried[robot_id] = day_key
        self._spawn(self._reflect(robot_id, day_key, start_today - 86_400_000, start_today))

    def _maybe_gather_topics(self, robot_id, now):
        """Every half hour, or when the time of day turns, a few fresh things to talk about."""
        if self.topics_chat is None:
            return
        period = day_period(now)
        tried = self.topics_tried[robot_id]
        if tried is not None and tried[1] == period and now - tried[0] < TOPICS_REFRESH_MS:
            return
        self.topics_tried[robot_id] = (now, period)
        self._spawn(self._gather_topics(robot_id, now))

    async def _gather_topics(self, robot_id, now):
        epoch = self.topics_epoch[robot_id]
        try:
            summary = ""
            memory = getattr(self.runtime, "memory", None)
            if memory is not None and robot_id in getattr(memory, "robot_ids", ()):
                persona_id = self.runtime.robots[robot_id].persona_id
                current = await memory.summary(robot_id, persona_id)
                if current.get("state") in ("current", "behind"):
                    summary = current.get("text") or ""
            day = [row["text"] for row in self.day[robot_id] if not row.get("person")][:5]
            system, user = topics_request(now, memory=summary, episodes=day, used=self.topics[robot_id])
            topics = parse_topics(await self.topics_chat.complete(system, user, max_tokens=TOPICS_TOKENS))
        except Exception:
            log.warning("inner_life topics failed robot=%s", robot_id, exc_info=True)
            return
        if epoch != self.topics_epoch[robot_id]:
            return
        self.topics[robot_id] = topics
        self._notify(robot_id)

    def memory_changed(self, robot_id):
        if self.topics_chat is not None and self.started and robot_id in self.topics:
            self._spawn(self._recheck_topics(robot_id))

    async def _recheck_topics(self, robot_id):
        try:
            persona_id = self.runtime.robots[robot_id].persona_id
            if (await self.runtime.memory.summary(robot_id, persona_id))["state"] != "stale":
                return
        except Exception:
            log.warning("inner_life topics recheck failed robot=%s", robot_id, exc_info=True)
        self._drop_topics(robot_id)
        self._notify(robot_id)

    def _drop_topics(self, robot_id):
        self.topics_epoch[robot_id] += 1
        self.topics_tried[robot_id] = None
        self.topics[robot_id] = []

    def _maybe_daily_mind(self, robot_id, now):
        """Once per Beijing day, grow 1-2 real-world ongoing thoughts & curiosities (Alice life-day)."""
        if self.alice_chat is None:
            return
        day_key = beijing_day(now).isoformat()
        current = self.daily_mind[robot_id]
        if (current is not None and current.day_key == day_key) or self.daily_mind_tried[robot_id] == day_key:
            return
        if not any(not row.get("person") for row in self.day[robot_id]):
            return  # nothing has happened to her yet: nothing to think about
        self.daily_mind_tried[robot_id] = day_key
        self._spawn(self._refresh_daily_mind(robot_id, day_key, now))

    async def _refresh_daily_mind(self, robot_id, day_key, now):
        astats = self.alice_stats[robot_id]
        try:
            summary_text = ""
            memory = getattr(self.runtime, "memory", None)
            if memory is not None and robot_id in getattr(memory, "robot_ids", ()):
                persona_id = getattr(self.runtime.robots.get(robot_id), "persona_id", "annie")
                if hasattr(memory, "summary"):
                    current = await memory.summary(robot_id, persona_id)
                    if current.get("state") in ("current", "behind"):
                        summary_text = current.get("text") or ""
            prev = self.daily_mind[robot_id]
            client = self.runtime.realtime.get(robot_id)
            self_notes = getattr(client, "self_notes", "") if client else ""
            recent_exp = [row["text"] for row in self.day[robot_id] if not row.get("person")][:6]
            system, user = daily_mind_request(
                now, recent_experiences=recent_exp, memory_summary=summary_text,
                yesterday_ongoing=prev.ongoing if prev else (), self_notes=self_notes,
            )
            raw = await asyncio.wait_for(
                self.alice_chat.complete(system, user, max_tokens=320),
                DAILY_MIND_TIMEOUT_SECONDS,
            )
            parsed = parse_daily_mind(raw, day_key, self.clock(), sources=[*recent_exp, summary_text])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            astats["daily_mind_failures"] += 1
            log.info("alice daily_mind failed robot=%s error=%s", robot_id, type(exc).__name__)
            return
        if not self.started or parsed is None:
            return
        self.daily_mind[robot_id] = parsed
        astats["daily_mind_runs"] += 1
        snap = parsed.to_dict()
        self._write(robot_id, lambda: rows.save_daily_mind(self.store, robot_id, snap))
        self._notify(robot_id)

    # ---- something on her mind (Alice equilibrium silence NSV > 0) -------------------
    def _thought_block(self, robot_id, now, view):
        client = self.runtime.realtime.get(robot_id)
        if client is None or not client.ready or client.speech is None:
            return "realtime_or_tts_unavailable"
        if not view or view.get("count", 0) < 1:
            return "no_face_in_view"
        if (client.speech_active or client.turn_id or client.response_id
                or client.speech.output_active()):
            return "conversation_busy"
        events = getattr(self.runtime, "events", None)
        if events is not None and events.pending.get(robot_id):
            return "external_event_pending"
        lookup = getattr(self.runtime, "lookup", None)
        if lookup is not None and lookup.has_active(robot_id):
            return "lookup_in_progress"
        quiet = time.monotonic() - client._last_conversation_activity_t
        if quiet * 1000 < QUIET_BEFORE_MS:
            return "conversation_recent"
        asked_quiet = getattr(client, "_asked_quiet_at", None)
        if asked_quiet is not None and time.monotonic() - asked_quiet < QUIET_AFTER_SLEEP_SECONDS:
            return "asked_to_be_quiet"
        dialogue = getattr(client, "dialogue", None)
        if dialogue is not None and dialogue.snapshot().get("followup") == "avoid":
            return "dialogue_declined"
        return self.proactive_block(robot_id, now)

    def _thoughts(self, robot_id, view, now):
        """What is on her mind right now, each with its drive pressure for NSV ranking."""
        used = set(self.thought_keys[robot_id])
        names = list(view.get("names") or [])
        alone = view.get("count") == 1
        found = []
        if alone and len(names) == 1:
            for row in self.threads[robot_id]:
                if row["person"] == names[0] and thread_visible(row, now):
                    found.append({"key": f"thread:{row['id']}:{row['asks']}", "weight": 0.75,
                                  "drive": "thread", "raw_pressure": 1.4, "kappa": 1.0,
                                  "person": names[0], "thread": row,
                                  "intent": f"想起{names[0]}之前说过{row['text']}，惦记着想问问后来怎样"})
                    break
        mood = settle(self.moods[robot_id], now)
        if mood.tone == "bored" and mood.reason == LONELY_REASON:
            found.append({"key": f"lonely:{mood.reason_ms}", "weight": 0.6,
                          "drive": "lonely", "raw_pressure": 0.9, "kappa": 1.0,
                          "intent": "好久没人跟你说话了，看到有人来有点高兴，想跟对方打个招呼聊两句"})
        for row in self.day[robot_id]:
            if (row["kind"] == "touch" and row["count"] >= 3
                    and now - row["updated_ms"] <= 15 * 60_000):
                found.append({"key": f"touch:{row['created_ms']}:{row['count'] // 3}",
                              "weight": 0.6, "drive": "touch", "raw_pressure": 0.9, "kappa": 1.0,
                              "intent": f"刚才{row['text'].removeprefix('有人')}好几次，想对这件事说点什么"})
                break
        daily = self.daily_mind[robot_id]
        if daily is not None and daily.day_key == beijing_day(now).isoformat():
            for idx, item in enumerate(daily.curiosities):
                if not item.spent:
                    found.append({
                        "key": f"curiosity:{daily.day_key}:{idx}",
                        "weight": 0.58, "drive": "curiosity", "raw_pressure": 0.85, "kappa": 1.0,
                        "curiosity_index": idx,
                        "intent": f"自己正琢磨着关于「{item.topic}」的一件小事：{item.hook}，想顺口抛给眼前的人问一句对方怎么看",
                    })
                    break
        moment = moment_now(now)
        if moment is not None:
            found.append({"key": f"moment:{beijing_day(now)}:{moment[0]}", "weight": 0.55,
                          "drive": "moment", "raw_pressure": 0.75, "kappa": 1.0,
                          "intent": moment[1]})
        reflection = self.reflection[robot_id]
        if reflection and reflection.get("self"):
            found.append({"key": f"self:{beijing_day(now)}", "weight": 0.5,
                          "drive": "self", "raw_pressure": 0.65, "kappa": 1.0,
                          "intent": f"想随口说说自己最近的状态：{reflection['self']}"})
        return [item for item in found if item["key"] not in used]

    def _set_thought(self, robot_id, status, **fields):
        state = self.thought_state[robot_id]
        if state.get("status") != status or state.get("intent") != fields.get("intent"):
            self.thought_state[robot_id] = {"status": status, "ts_ms": self.clock(), **fields}

    def _watch_audience(self, robot_id, now):
        """Everyone gone for a minute: whoever comes next is not the one who ignored or hurt her."""
        view = self._view(robot_id)
        if view is None or view.get("count", 0) > 0:
            self.alone_since[robot_id] = None  # no camera says nothing about who is there
        elif self.alone_since[robot_id] is None:
            self.alone_since[robot_id] = now
        elif now - self.alone_since[robot_id] >= NEW_AUDIENCE_MS:
            self.alone_since[robot_id] = float("inf")  # counted once
            self.audience[robot_id] += 1
            self._close_stretch(robot_id)
            self.stranger_attachment[robot_id] = PersonAttachment()
            if not self.affect[robot_id].scope.startswith("@"):
                self.affect[robot_id] = AliceAffect()
                self.last_stop_text[robot_id] = ""
            palette = self.palette_mood[robot_id]
            self.palette_mood[robot_id] = replace(
                palette, hurt_scopes={k: v for k, v in palette.hurt_scopes.items() if k.startswith("@")})
            self.unanswered_proactive[robot_id] = 0
            if self.mood_scope[robot_id] == self._current_chat_id(robot_id):
                self.mood_scope[robot_id] = None

    def _consider_thoughts(self, robot_id, now):
        view = self._view(robot_id)
        blocked = self._thought_block(robot_id, now, view)
        if blocked:
            self._set_thought(robot_id, blocked)
            return
        candidates = self._thoughts(robot_id, view, now)
        if not candidates:
            self._set_thought(robot_id, "nothing_on_mind")
            return
        recent_pro = [at for at in self.proactive[robot_id] if now - at < 3_600_000]
        ms_since = (now - max(recent_pro)) if recent_pro else None
        valence_delta = affect_valence_at(self.affect[robot_id], now) - self.affect[robot_id].home
        rej_aversion = rejection_cost(self.rejection[robot_id], now)
        scored = []
        for item in candidates:
            person = item.get("person")
            att = self.attachments[robot_id].get(person) if person else None
            nsv = score_proactive_nsv(
                ProactiveCandidate(
                    key=item["key"], drive=item.get("drive", "moment"),
                    raw_pressure=item.get("raw_pressure", item["weight"]),
                    kappa=item.get("kappa", 1.0), intent=item["intent"], person=person,
                ),
                proactive_count_1h=len(recent_pro),
                ms_since_last_proactive=ms_since,
                reciprocity_unanswered=self.unanswered_proactive[robot_id],
                aversion=rej_aversion,
                attachment=att, now_ms=now, valence_delta=valence_delta,
            )
            scored.append((nsv, item))
        best_nsv, best = max(scored, key=lambda pair: (pair[0], pair[1]["weight"]))
        self.alice_stats[robot_id]["last_nsv"] = {
            "key": best["key"], "nsv": best_nsv, "ts_ms": now,
        }
        if best["weight"] < THOUGHT_THRESHOLD or best_nsv <= 0:
            self._set_thought(robot_id, "below_threshold", intent=best["intent"],
                              weight=best["weight"], nsv=best_nsv)
            return
        person = best.get("person")
        prompt = thought_prompt(best["intent"], person=person, mood=mood_text(
            self._mood_with(robot_id, person), now, with_reason=person is not None))
        row = self.runtime.events.route(robot_id, NormalizedEvent(
            kind="inner.thought", source="inner", payload={"prompt": prompt, "key": best["key"]},
            ts_ms=now, ttl_ms=THOUGHT_TTL_MS), f"inner:{robot_id}")
        if row.get("status") != "waiting":
            self._set_thought(robot_id, "not_queued:" + str(row.get("reason")),
                              intent=best["intent"], weight=best["weight"], nsv=best_nsv)
            return
        self.thought_keys[robot_id].append(best["key"])
        self.note_proactive(robot_id)
        self.feedback[robot_id] = record_her_reply(self.feedback[robot_id], now, proactive=True)
        self.unanswered_proactive[robot_id] += 1
        self.stats[robot_id]["thoughts_spoken"] += 1
        if best.get("thread") is not None:
            self._mark_asked(robot_id, [best["thread"]], now)
        if best.get("curiosity_index") is not None and self.daily_mind[robot_id] is not None:
            idx = best["curiosity_index"]
            cur = self.daily_mind[robot_id]
            next_items = tuple(
                replace(c, spent=True) if i == idx else c for i, c in enumerate(cur.curiosities)
            )
            self.daily_mind[robot_id] = replace(cur, curiosities=next_items)
            snap = self.daily_mind[robot_id].to_dict()
            self._write(robot_id, lambda: rows.save_daily_mind(self.store, robot_id, snap))
        self._set_thought(robot_id, "queued", intent=best["intent"],
                          weight=best["weight"], nsv=best_nsv)

    # ---- persistence and plumbing ----------------------------------------------------
    def _remember(self, robot_id, kind, text, *, person=None, chat_id=None, at_ms=None):
        day = self.day[robot_id]
        now = self.clock()
        if at_ms is None and repeats(day[0] if day else None, kind, text, now):
            row = day[0]
            row["count"] += 1
            row["updated_ms"] = now
            self._write(robot_id, lambda: rows.bump_experience(
                self.store, robot_id, row["id"], now_ms=now) if row["id"] else None)
            return
        created = now if at_ms is None else at_ms
        row = {"id": None, "kind": kind, "text": text, "person": person, "chat_id": chat_id,
               "count": 1, "created_ms": created, "updated_ms": now}
        day.append(row)
        day.sort(key=lambda item: item["created_ms"], reverse=True)
        del day[DAY_ROWS:]

        def insert():
            saved = rows.add_experience(self.store, robot_id, kind, text, now_ms=created,
                                        keep_after_ms=now - self.keep_ms,
                                        person=person, chat_id=chat_id)
            row["id"] = saved["id"]

        self._write(robot_id, insert)

    def _save_mood(self, robot_id):
        snapshot = self.moods[robot_id].to_row()
        self._write(robot_id, lambda: rows.save_mood(self.store, robot_id, snapshot))

    def _write(self, robot_id, operation):
        async def run():
            # One lock per robot keeps an insert ahead of the update that needs its id.
            async with self.locks[robot_id]:
                try:
                    await asyncio.to_thread(operation)
                except Exception:
                    self.stats[robot_id]["write_failures"] += 1
                    log.exception("inner_life write failed robot=%s", robot_id)

        self._spawn(run())

    def _spawn(self, coroutine, *, owner=None):
        if len(self.tasks) >= MAX_TASKS:
            coroutine.close()
            log.warning("inner_life task dropped: %d pending", len(self.tasks))
            return
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        if owner and owner[1]:
            self.person_tasks[task] = owner
            task.add_done_callback(self.person_tasks.pop)

    def _notify(self, robot_id):
        text = self.hint(robot_id, brief=self._brief_enabled(robot_id))
        if text == self.notified[robot_id]:
            return
        self.notified[robot_id] = text
        client = self.runtime.realtime.get(robot_id)
        if client is None:
            return
        mood = settle(self.moods[robot_id], self.clock())
        client.publish("inner_life.changed", mood=mood_label(mood, self.clock()),
                       energy=energy_label(mood.energy), reason=mood.reason)
        client.inner_changed()

    def tick(self):
        now = self.clock()
        for robot_id, stretch in self.stretch.items():
            if stretch is not None and now - stretch["last_ms"] > self.close_ms:
                self._close_stretch(robot_id)
            self._maybe_reflect(robot_id, now)
            self._maybe_gather_topics(robot_id, now)
            self._maybe_daily_mind(robot_id, now)
            self._watch_audience(robot_id, now)
            director = getattr(self.runtime.realtime.get(robot_id), "director", None)
            if director:
                director.check_owner()
            if getattr(self.runtime, "events", None) is not None:
                self._consider_thoughts(robot_id, now)
            self._notify(robot_id)

    async def _run(self):
        while self.started:
            await asyncio.sleep(TICK_SECONDS)
            try:
                self.tick()
            except Exception:
                log.exception("inner_life tick failed")
