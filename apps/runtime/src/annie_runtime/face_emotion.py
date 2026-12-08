"""Per-robot facial emotion perception and multimodal brain expression service.

Runs asynchronously beside the real-time speech path (never awaited by PCM,
ASR, Realtime, or TTS). Uses the decision model (d3 with LiveKit camera frame
when ready, else DashScope decision) together with the main text model
(qwen3.8-flash) to:
1. Perceive the person's facial emotion and describe it in plain Chinese.
2. Deliberate on how the robot should respond (observe, action, sound, speech,
   or a combination) and execute through the existing ActionCoordinator and
   EventService / TurnCoordinator boundaries.
3. Publish real-time ``emotion.perceived`` and ``emotion.output`` events for
   both the workbench (SSE/REST) and the external data screen (reb_display).
"""

import asyncio
import base64
import logging
import time
from collections import deque
from uuid import uuid4

from annie_adapters.decision import error_kind
from annie_brain.face_emotion import (
    EMOTIONS,
    INTENSITIES,
    apply_output_policy,
    build_emotion_speech_prompt,
    candidate_actions,
    emotion_brain_prompt,
    emotion_meta,
    face_emotion_decision_state,
    face_emotion_questions,
    fallback_brain_plan,
    normalize_emotion,
    output_mode_meta,
    parse_brain_plan,
    parse_decision_answers,
    sanitize_subject_for_display,
    sanitize_text_for_display,
)
from annie_core import NormalizedEvent

from annie_runtime.display import build_display_message

log = logging.getLogger(__name__)

HISTORY_LIMIT = 30
TICK_SECONDS = 2.0
PERIODIC_SCAN_SECONDS = 10.0
DECISION_TIMEOUT_SECONDS = 2.0
LLM_TIMEOUT_SECONDS = 6.0
SLEEP_QUIET_SECONDS = 30 * 60
EMOTION_EVENT_TTL_MS = 12_000
MAX_TASKS = 16


class FaceEmotionService:
    def __init__(
        self,
        runtime,
        *,
        llm=None,
        enabled=True,
        min_interval_seconds=5.0,
        change_interval_seconds=2.5,
        voice_cooldown_seconds=35.0,
        action_cooldown_seconds=10.0,
        speech_quiet_seconds=15.0,
        d3_min_confidence=0.45,
        use_camera_frame=True,
        clock=None,
        wall_clock=None,
    ):
        self.runtime = runtime
        self.llm = llm
        self.enabled = bool(enabled)
        self.min_interval = float(min_interval_seconds)
        self.change_interval = float(change_interval_seconds)
        self.voice_cooldown = float(voice_cooldown_seconds)
        self.action_cooldown = float(action_cooldown_seconds)
        self.speech_quiet = float(speech_quiet_seconds)
        self.d3_min_confidence = float(d3_min_confidence)
        self.use_camera_frame = bool(use_camera_frame)
        self.clock = clock or time.monotonic
        self.wall_clock = wall_clock or (lambda: time.time_ns() // 1_000_000)

        robots = tuple(runtime.robots)
        self.locks = {robot_id: asyncio.Lock() for robot_id in robots}
        self.history = {robot_id: deque(maxlen=HISTORY_LIMIT) for robot_id in robots}
        self.latest = dict.fromkeys(robots)
        self.presence = dict.fromkeys(robots, False)
        self.last_scan_at = dict.fromkeys(robots, -1e9)
        self.last_voice_at = dict.fromkeys(robots, -1e9)
        self.last_action_at = dict.fromkeys(robots, -1e9)
        self.last_raw_expr = dict.fromkeys(robots)
        self.last_emotion = dict.fromkeys(robots)
        self.event_cycles = {robot_id: {} for robot_id in robots}  # event_id -> cycle_id
        self.turn_cycles = {robot_id: {} for robot_id in robots}   # turn_id -> cycle_id
        self.stats = {
            robot_id: {
                "scans": 0,
                "perceived": 0,
                "actions_sent": 0,
                "voices_submitted": 0,
                "decision_failures": 0,
                "llm_failures": 0,
                "last_error": None,
            }
            for robot_id in robots
        }
        self.tasks = set()
        self.worker = None
        self.started = False

    # ---- lifecycle --------------------------------------------------------------------
    async def start(self):
        if not self.enabled or self.started:
            return
        self.started = True
        self.worker = asyncio.create_task(self._run(), name="face-emotion")

    async def close(self):
        self.started = False
        pending = [*self.tasks, *([self.worker] if self.worker else [])]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self.tasks.clear()
        self.worker = None
        if self.llm is not None and hasattr(self.llm, "close"):
            await self.llm.close()

    async def _run(self):
        while self.started:
            await asyncio.sleep(TICK_SECONDS)
            if not self.started:
                return
            for robot_id in tuple(self.runtime.robots):
                self._maybe_schedule(robot_id, periodic=True)

    # ---- hooks ------------------------------------------------------------------------
    def on_visual_update(self, robot_id):
        """Called non-blockingly when visualllm or visualdata face tracks arrive."""
        if not self.enabled or not self.started or robot_id not in self.locks:
            return
        self._maybe_schedule(robot_id, periodic=False)

    def _maybe_schedule(self, robot_id, *, periodic):
        if self.locks[robot_id].locked():
            return
        monitor = self.runtime.room_monitors.get(robot_id)
        scene = monitor.emotion_scene() if monitor is not None else None
        now = self.clock()
        elapsed = now - self.last_scan_at[robot_id]

        # Detect person leaving view cleanly once.
        if scene is not None and not scene["person_present"]:
            if self.presence[robot_id]:
                self.presence[robot_id] = False
                self.last_raw_expr[robot_id] = None
                self._note_no_person(robot_id, scene["source"])
            return

        # Decide whether we have visual input (scene with person, or fresh camera frame + d3).
        has_person_scene = scene is not None and scene["person_present"]
        has_live_camera = self._has_fresh_camera(robot_id) and self._d3_ready()
        if not has_person_scene and not has_live_camera:
            if self.presence[robot_id] and elapsed >= PERIODIC_SCAN_SECONDS:
                self.presence[robot_id] = False
                self._note_no_person(robot_id, "visual_stale")
            return

        raw_expr = scene.get("raw_expression") if scene else None
        expr_changed = bool(raw_expr and raw_expr != self.last_raw_expr[robot_id])
        if periodic:
            if elapsed < PERIODIC_SCAN_SECONDS:
                return
        else:
            needed = self.change_interval if expr_changed else self.min_interval
            if elapsed < needed:
                return
        self.last_raw_expr[robot_id] = raw_expr
        self._spawn(self.analyze_now(robot_id, manual=False))

    def on_event_status(self, robot_id, event_id, *, status, turn_id=None, reason=None):
        """Called by EventService when a vision.emotion event is submitted/dropped/expired."""
        if robot_id not in self.event_cycles or not event_id:
            return
        cycle_id = self.event_cycles[robot_id].get(event_id)
        if not cycle_id:
            return
        record = self._find_cycle(robot_id, cycle_id)
        if record is None:
            return
        record["speech_status"] = status
        if reason:
            record["speech_reason"] = reason
        if turn_id:
            record["turn_id"] = turn_id
            self.turn_cycles[robot_id][turn_id] = cycle_id
            if len(self.turn_cycles[robot_id]) > HISTORY_LIMIT:
                oldest = next(iter(self.turn_cycles[robot_id]))
                self.turn_cycles[robot_id].pop(oldest, None)
        if status in {"dropped", "expired", "failed"}:
            self.event_cycles[robot_id].pop(event_id, None)
            self._emit_output(robot_id, record, stage="updated")

    def on_turn_text(self, robot_id, turn_id, text, *, status=None, final=False):
        """Attach the real spoken text once Realtime finishes an emotion-triggered turn."""
        if robot_id not in self.turn_cycles or not turn_id:
            return
        cycle_id = self.turn_cycles[robot_id].get(turn_id)
        if not cycle_id:
            return
        record = self._find_cycle(robot_id, cycle_id)
        if record is None:
            return
        cleaned = str(text or "").strip()[:300]
        if cleaned:
            record["speech_text"] = cleaned
        if status:
            record["speech_status"] = status
        elif final:
            record["speech_status"] = "completed"
        if final:
            self.turn_cycles[robot_id].pop(turn_id, None)
            self._emit_output(robot_id, record, stage="completed")
        elif cleaned:
            self._emit_output(robot_id, record, stage="speaking")

    # ---- core analysis pipeline -------------------------------------------------------
    async def analyze_now(
        self,
        robot_id,
        *,
        manual=False,
        expression=None,
        scene_note=None,
        force_output=False,
    ):
        if robot_id not in self.locks:
            raise KeyError(robot_id)
        async with self.locks[robot_id]:
            return await self._analyze_locked(
                robot_id,
                manual=manual,
                expression=expression,
                scene_note=scene_note,
                force_output=force_output,
            )

    async def _analyze_locked(
        self,
        robot_id,
        *,
        manual,
        expression,
        scene_note,
        force_output,
    ):
        started = self.clock()
        self.last_scan_at[robot_id] = started
        self.stats[robot_id]["scans"] += 1
        cycle_id = uuid4().hex[:12]

        monitor = self.runtime.room_monitors.get(robot_id)
        live_scene = monitor.emotion_scene() if monitor is not None else None
        images, frame_age_ms = await self._camera_image(robot_id) if (
            self.use_camera_frame and not expression and not scene_note
        ) else ([], None)

        if expression or scene_note:
            scene = {
                "person_present": True,
                "people_count": 1,
                "source": "manual_test",
                "subject": "面前这位朋友",
                "subject_known": False,
                "raw_expression": str(expression or "").strip()[:24] or None,
                "person_action": None,
                "scene_summary": str(scene_note or "").strip()[:260]
                or (f"画面中面前这位朋友表情：{expression}" if expression else "手动测试触发画面"),
                "visitor_names": [],
                "age_ms": 0,
            }
        elif live_scene is not None and live_scene["person_present"]:
            scene = live_scene
        elif images and self._d3_ready():
            scene = {
                "person_present": True,
                "people_count": 1,
                "source": "livekit_camera",
                "subject": "面前这位朋友",
                "subject_known": False,
                "raw_expression": None,
                "person_action": None,
                "scene_summary": "摄像头实时画面",
                "visitor_names": [],
                "age_ms": frame_age_ms,
            }
        else:
            self.presence[robot_id] = False
            if manual:
                record = self._empty_record(
                    robot_id, cycle_id, source="no_person",
                    note="当前画面里没有人或视觉尚未收到新画面，请让访客面向摄像头或填入测试表情后再试。",
                )
                self._store(robot_id, record)
                self._emit_perceived(robot_id, record)
                return record
            return None

        client = self.runtime.realtime.get(robot_id)
        persona_label = self._persona_label(robot_id, client)
        mood_text = self._mood_text(robot_id)
        busy_talking = self._is_busy_talking(robot_id, client)
        sleep_quiet = self._is_sleep_quiet(robot_id, client)
        allowed, catalog = self._robot_actions(robot_id)
        action_choices = candidate_actions(allowed, catalog)

        # Stage 1: Decision model (d3 with camera JPEG when available, else DashScope decision)
        decision_hint, decision_model, decision_ms = await self._run_decision(
            robot_id, client, scene, images, persona_label, mood_text, busy_talking, action_choices,
        )
        if decision_hint is not None and not decision_hint.get("person_visible", True) and not manual:
            if self.presence[robot_id]:
                self.presence[robot_id] = False
                self._note_no_person(robot_id, scene["source"])
            return None

        self.presence[robot_id] = True
        self.stats[robot_id]["perceived"] += 1

        # Stage 2: Main LLM plain-language brain perception & deliberation (or deterministic fallback)
        raw_emotion = (
            decision_hint["emotion"] if decision_hint is not None
            else normalize_emotion(scene.get("raw_expression") or scene.get("scene_summary"))
        )
        raw_intensity = (decision_hint or {}).get("intensity") or "moderate"
        confidence = (decision_hint or {}).get("confidence")
        can_speak = (
            client is not None and client.ready and not sleep_quiet
            and (force_output or (not busy_talking and self.clock() - self.last_voice_at[robot_id] >= self.voice_cooldown))
        )

        plan, llm_model, llm_ms = await self._run_brain_llm(
            robot_id, scene, decision_hint, persona_label, mood_text, busy_talking,
            action_choices, allowed, can_speak,
        )
        if plan is None:
            plan = fallback_brain_plan(
                emotion=raw_emotion,
                intensity=raw_intensity,
                subject_label=scene.get("subject") or "面前这位朋友",
                person_action=scene.get("person_action"),
                preferred_mode=(decision_hint or {}).get("output_mode"),
                preferred_action=(decision_hint or {}).get("action_script"),
                allowed_actions=allowed,
                catalog=catalog,
                busy_talking=busy_talking,
            )

        models_used = [m for m in (decision_model, llm_model) if m]
        model_label = " + ".join(models_used) if models_used else "rule-fallback"
        perceive_ms = round((self.clock() - started) * 1000, 1)

        # Apply safety, cooldown, quiet-mode & per-robot allowlist policy
        now = self.clock()
        gated = apply_output_policy(
            plan,
            allowed_actions=allowed,
            catalog=catalog,
            actions_enabled=self._actions_enabled(),
            can_voice=bool(client is not None and client.ready),
            busy_talking=busy_talking,
            sleep_quiet=sleep_quiet,
            voice_cooldown=(now - self.last_voice_at[robot_id]) < self.voice_cooldown,
            action_cooldown=(now - self.last_action_at[robot_id]) < self.action_cooldown,
            confidence=confidence,
            min_confidence=self.d3_min_confidence,
            force_output=force_output,
        )

        emo_meta = emotion_meta(gated["emotion"])
        visitor_names = scene.get("visitor_names") or []
        ts_ms = self.wall_clock()
        record = {
            "cycle_id": cycle_id,
            "robot_id": robot_id,
            "room_id": self.runtime.robots[robot_id].config.room_id,
            "ts_ms": ts_ms,
            "person_present": True,
            "people_count": scene.get("people_count", 1),
            "source": scene.get("source", "unknown"),
            "subject": scene.get("subject") or "面前这位朋友",
            "display_subject": sanitize_subject_for_display(scene.get("subject")),
            "raw_expression": scene.get("raw_expression"),
            "emotion": gated["emotion"],
            "emotion_label": gated.get("emotion_label") or emo_meta["label"],
            "emoji": emo_meta["emoji"],
            "intensity": gated.get("intensity", "moderate"),
            "intensity_label": INTENSITIES.get(gated.get("intensity", "moderate"), "明显"),
            "confidence": confidence,
            "has_image": bool(images),
            "frame_age_ms": frame_age_ms,
            "perception_text": gated["perception_text"],
            "display_perception_text": sanitize_text_for_display(gated["perception_text"], visitor_names),
            "thinking_text": gated["thinking_text"],
            "display_thinking_text": sanitize_text_for_display(gated["thinking_text"], visitor_names),
            "output_mode": gated["output_mode"],
            "output_mode_label": gated["output_mode_label"],
            "channels": list(gated["channels"]),
            "output_text": gated["output_text"],
            "display_output_text": sanitize_text_for_display(gated["output_text"], visitor_names),
            "action_script": gated.get("action_script"),
            "action_name": gated.get("action_name"),
            "action_status": "none",
            "expression": gated.get("expression"),
            "sound_cue": gated.get("sound_cue"),
            "speech_intent": gated.get("speech_intent"),
            "speech_status": "none",
            "speech_reason": None,
            "speech_text": None,
            "turn_id": None,
            "gate_reason": gated.get("gate_reason"),
            "model": model_label,
            "decision_model": decision_model,
            "llm_model": llm_model,
            "decision_ms": decision_ms,
            "llm_ms": llm_ms,
            "latency_ms": perceive_ms,
            "stage": "perceived",
        }

        self.last_emotion[robot_id] = record["emotion"]
        self._store(robot_id, record)
        # Step 1 real-time broadcast: perceived!
        self._emit_perceived(robot_id, record)

        # Step 2 execute chosen multimodal output channels
        await self._execute_output(robot_id, client, record, force_output=force_output)
        record["latency_ms"] = round((self.clock() - started) * 1000, 1)
        record["stage"] = "executed"
        self._emit_output(robot_id, record, stage="executed")

        log.info(
            "face_emotion robot=%s cycle=%s source=%s image=%s emotion=%s(%s) conf=%s "
            "mode=%s action=%s(%s) speech=%s model=%s latency_ms=%s",
            robot_id, cycle_id, record["source"], record["has_image"],
            record["emotion"], record["intensity"], record["confidence"],
            record["output_mode"], record["action_script"], record["action_status"],
            record["speech_status"], record["model"], record["latency_ms"],
        )
        return record

    async def _run_decision(self, robot_id, client, scene, images, persona_label,
                            mood_text, busy_talking, action_choices):
        judge, decision_client, model = self._decision_client(client)
        if decision_client is None:
            return None, None, None
        started = self.clock()
        use_images = images if judge == "d3" and images else []
        questions = face_emotion_questions(has_image=bool(use_images), actions=action_choices)
        state = face_emotion_decision_state(
            scene_summary=scene.get("scene_summary", ""),
            raw_expression=scene.get("raw_expression"),
            person_action=scene.get("person_action"),
            persona_label=persona_label,
            mood_text=mood_text,
            busy_talking=busy_talking,
            last_emotion=self.last_emotion[robot_id],
        )
        try:
            async with asyncio.timeout(DECISION_TIMEOUT_SECONDS):
                answers = await decision_client.ask(
                    state, questions, **({"images": use_images} if use_images else {}),
                )
            parsed = parse_decision_answers(answers, allowed_actions=tuple(action_choices))
            return parsed, model, round((self.clock() - started) * 1000, 1)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err = error_kind(exc)
            self.stats[robot_id]["decision_failures"] += 1
            self.stats[robot_id]["last_error"] = f"decision:{err}"
            if judge == "d3" and getattr(self.runtime, "d3", None) is not None:
                self.runtime.d3.failed(err)
            log.info("face_emotion decision failed robot=%s model=%s error=%s", robot_id, model, err)
            return None, None, round((self.clock() - started) * 1000, 1)

    async def _run_brain_llm(self, robot_id, scene, decision_hint, persona_label, mood_text,
                             busy_talking, action_choices, allowed, can_speak):
        if self.llm is None:
            return None, None, None
        started = self.clock()
        model = getattr(self.llm, "model", "llm")
        system, user = emotion_brain_prompt(
            scene_summary=scene.get("scene_summary", ""),
            subject_label=scene.get("subject") or "面前这位朋友",
            raw_expression=scene.get("raw_expression"),
            person_action=scene.get("person_action"),
            decision_hint=decision_hint,
            persona_label=persona_label,
            mood_text=mood_text,
            busy_talking=busy_talking,
            actions=action_choices,
            can_speak=can_speak,
        )
        try:
            async with asyncio.timeout(LLM_TIMEOUT_SECONDS):
                raw = await self.llm.complete(system, user, max_tokens=320)
            parsed = parse_brain_plan(raw, allowed_actions=allowed)
            if parsed is None:
                self.stats[robot_id]["llm_failures"] += 1
                self.stats[robot_id]["last_error"] = "llm:invalid_json"
            return parsed, model, round((self.clock() - started) * 1000, 1)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err = error_kind(exc)
            self.stats[robot_id]["llm_failures"] += 1
            self.stats[robot_id]["last_error"] = f"llm:{err}"
            log.info("face_emotion llm failed robot=%s model=%s error=%s", robot_id, model, err)
            return None, None, round((self.clock() - started) * 1000, 1)

    async def _execute_output(self, robot_id, client, record, *, force_output=False):
        channels = record["channels"]
        robot = self.runtime.robots[robot_id]
        cycle_id = record["cycle_id"]

        # 1. Physical action / expression script via ActionCoordinator.perform_now
        if "action" in channels and record.get("action_script"):
            actions = getattr(self.runtime, "actions", None)
            if actions is None or not actions.enabled:
                record["action_status"] = "not_configured"
            else:
                try:
                    result = await actions.perform_now(
                        robot_id, f"emo-{cycle_id}", f"emo-{cycle_id}",
                        robot.generation, record["action_script"],
                    )
                    status = result.get("status", "unknown")
                except Exception as exc:
                    status = f"error:{type(exc).__name__}"
                record["action_status"] = status
                if status in {"published_unknown", "send_unknown"}:
                    self.last_action_at[robot_id] = self.clock()
                    self.stats[robot_id]["actions_sent"] += 1

        # 2. Sound or Speech via EventService -> EventPolicy -> TurnCoordinator -> Realtime
        if any(ch in {"sound", "speech"} for ch in channels):
            events = getattr(self.runtime, "events", None)
            if events is None or client is None or not client.ready:
                record["speech_status"] = "realtime_unavailable"
            else:
                prompt = build_emotion_speech_prompt(
                    emotion_label=record["emotion_label"],
                    perception_text=record["perception_text"],
                    mode=record["output_mode"],
                    sound_cue=record.get("sound_cue"),
                    speech_intent=record.get("speech_intent"),
                )
                event_id = f"emo-{cycle_id}"
                self.event_cycles[robot_id][event_id] = cycle_id
                if len(self.event_cycles[robot_id]) > HISTORY_LIMIT:
                    oldest = next(iter(self.event_cycles[robot_id]))
                    self.event_cycles[robot_id].pop(oldest, None)
                row = events.route(
                    robot_id,
                    NormalizedEvent(
                        kind="vision.emotion",
                        source="face_emotion",
                        event_id=event_id,
                        payload={
                            "prompt": prompt,
                            "emotion": record["emotion"],
                            "output_mode": record["output_mode"],
                            "cycle_id": cycle_id,
                            "force_output": bool(force_output),
                        },
                        ts_ms=self.wall_clock(),
                        ttl_ms=EMOTION_EVENT_TTL_MS,
                    ),
                    f"face_emotion:{robot_id}",
                )
                record["speech_status"] = row.get("status", "observed")
                record["speech_reason"] = row.get("reason")
                if row.get("decision") == "need_response" and row.get("status") != "dropped":
                    self.last_voice_at[robot_id] = self.clock()
                    self.stats[robot_id]["voices_submitted"] += 1

    # ---- emission & snapshots ---------------------------------------------------------
    def _note_no_person(self, robot_id, source):
        cycle_id = uuid4().hex[:12]
        record = self._empty_record(robot_id, cycle_id, source=source, note="当前画面里没有人，正在静候访客。")
        self._store(robot_id, record)
        self._emit_perceived(robot_id, record)

    def _empty_record(self, robot_id, cycle_id, *, source, note):
        ts_ms = self.wall_clock()
        return {
            "cycle_id": cycle_id,
            "robot_id": robot_id,
            "room_id": self.runtime.robots[robot_id].config.room_id,
            "ts_ms": ts_ms,
            "person_present": False,
            "people_count": 0,
            "source": source,
            "subject": None,
            "display_subject": None,
            "raw_expression": None,
            "emotion": "neutral",
            "emotion_label": "无人画面",
            "emoji": "👀",
            "intensity": "subtle",
            "intensity_label": "细微",
            "confidence": None,
            "has_image": False,
            "frame_age_ms": None,
            "perception_text": note,
            "display_perception_text": note,
            "thinking_text": "画面里还没有人，先安静待命。",
            "display_thinking_text": "画面里还没有人，先安静待命。",
            "output_mode": "observe",
            "output_mode_label": output_mode_meta("observe")["label"],
            "channels": [],
            "output_text": "当前暂不触发动作或发声。",
            "display_output_text": "当前暂不触发动作或发声。",
            "action_script": None,
            "action_name": None,
            "action_status": "none",
            "expression": "中",
            "sound_cue": None,
            "speech_intent": None,
            "speech_status": "none",
            "speech_reason": None,
            "speech_text": None,
            "turn_id": None,
            "gate_reason": "no_person",
            "model": None,
            "decision_model": None,
            "llm_model": None,
            "decision_ms": None,
            "llm_ms": None,
            "latency_ms": 0.0,
            "stage": "idle",
        }

    def _store(self, robot_id, record):
        self.latest[robot_id] = record
        self.history[robot_id].appendleft(record)

    def _find_cycle(self, robot_id, cycle_id):
        for item in self.history[robot_id]:
            if item["cycle_id"] == cycle_id:
                return item
        return None

    def _perceived_payload(self, record):
        return {
            "cycle_id": record["cycle_id"],
            "person_present": record["person_present"],
            "people_count": record["people_count"],
            "subject": record["subject"],
            "display_subject": record["display_subject"],
            "emotion": record["emotion"],
            "emotion_label": record["emotion_label"],
            "emoji": record["emoji"],
            "intensity": record["intensity"],
            "intensity_label": record["intensity_label"],
            "confidence": record["confidence"],
            "perception_text": record["perception_text"],
            "display_perception_text": record["display_perception_text"],
            "source": record["source"],
            "has_image": record["has_image"],
            "frame_age_ms": record["frame_age_ms"],
            "model": record["model"],
            "latency_ms": record["latency_ms"],
            "ts_ms": record["ts_ms"],
        }

    def _output_payload(self, record, *, stage):
        return {
            "cycle_id": record["cycle_id"],
            "stage": stage,
            "emotion": record["emotion"],
            "emotion_label": record["emotion_label"],
            "emoji": record["emoji"],
            "perception_text": record["perception_text"],
            "display_perception_text": record["display_perception_text"],
            "thinking_text": record["thinking_text"],
            "display_thinking_text": record["display_thinking_text"],
            "output_mode": record["output_mode"],
            "output_mode_label": record["output_mode_label"],
            "channels": list(record["channels"]),
            "output_text": record["output_text"],
            "display_output_text": record["display_output_text"],
            "action_script": record["action_script"],
            "action_name": record["action_name"],
            "action_status": record["action_status"],
            "expression": record["expression"],
            "sound_cue": record["sound_cue"],
            "speech_intent": record["speech_intent"],
            "speech_status": record["speech_status"],
            "speech_reason": record["speech_reason"],
            "speech_text": record["speech_text"],
            "turn_id": record["turn_id"],
            "gate_reason": record["gate_reason"],
            "source": record["source"],
            "model": record["model"],
            "latency_ms": record["latency_ms"],
            "ts_ms": self.wall_clock(),
        }

    def _emit_perceived(self, robot_id, record):
        payload = self._perceived_payload(record)
        self._publish(robot_id, "emotion.perceived", payload)

    def _emit_output(self, robot_id, record, *, stage):
        payload = self._output_payload(record, stage=stage)
        self._publish(robot_id, "emotion.output", payload)

    def _publish(self, robot_id, kind, payload):
        client = self.runtime.realtime.get(robot_id)
        if client is not None:
            client.publish(kind, **payload)
            return
        box = getattr(self.runtime, "display_outboxes", {}).get(robot_id)
        if box is not None:
            box.observe(kind, payload)

    def summary(self, robot_id):
        """Compact summary embedded in /room-observations for the workbench pill."""
        latest = self.latest.get(robot_id)
        if not self.enabled:
            return {"enabled": False, "state": "disabled"}
        if latest is None:
            return {"enabled": True, "state": "waiting", "person_present": False,
                    "emotion": None, "emotion_label": None, "emoji": None,
                    "output_mode": None, "output_mode_label": None,
                    "perception_text": None, "output_text": None, "ts_ms": None}
        return {
            "enabled": True,
            "state": "active" if latest["person_present"] else "idle",
            "person_present": latest["person_present"],
            "emotion": latest["emotion"],
            "emotion_label": latest["emotion_label"],
            "emoji": latest["emoji"],
            "output_mode": latest["output_mode"],
            "output_mode_label": latest["output_mode_label"],
            "perception_text": latest["perception_text"],
            "output_text": latest["output_text"],
            "ts_ms": latest["ts_ms"],
        }

    def snapshot(self, robot_id):
        if robot_id not in self.locks:
            raise KeyError(robot_id)
        room_id = self.runtime.robots[robot_id].config.room_id
        client = self.runtime.realtime.get(robot_id)
        judge, _dc, decision_model = self._decision_client(client)
        latest = self.latest.get(robot_id)
        display_messages = []
        if latest is not None:
            m1 = build_display_message("emotion.perceived", self._perceived_payload(latest), robot_id, room_id)
            if m1 is not None:
                display_messages.append(m1)
            if latest["person_present"]:
                m2 = build_display_message(
                    "emotion.output",
                    self._output_payload(latest, stage=latest.get("stage") or "executed"),
                    robot_id, room_id,
                )
                if m2 is not None:
                    display_messages.append(m2)
        display_url = None
        if self.runtime.room_server is not None and "display" in self.runtime.room_server.channels:
            display_url = self.runtime.room_server.url_for(room_id, "display")
        frames = getattr(self.runtime, "camera_frames", {}).get(robot_id)
        return {
            "robot_id": robot_id,
            "room_id": room_id,
            "enabled": self.enabled,
            "started": self.started,
            "person_present": bool(self.presence.get(robot_id)),
            "models": {
                "decision_judge": judge,
                "decision_model": decision_model,
                "llm_model": getattr(self.llm, "model", None) if self.llm is not None else None,
            },
            "camera": frames.snapshot() if frames is not None else None,
            "actions_enabled": self._actions_enabled(),
            "display_channel": display_url,
            "latest": latest,
            "history": list(self.history[robot_id]),
            "display_messages": display_messages,
            "stats": dict(self.stats[robot_id]),
            "emotions": [{"id": k, "label": v["label"], "emoji": v["emoji"]}
                         for k, v in EMOTIONS.items()],
        }

    # ---- helpers ----------------------------------------------------------------------
    def _decision_client(self, client):
        d3 = getattr(self.runtime, "d3", None)
        if d3 is not None and d3.ready:
            return "d3", d3.client, d3.model
        decision = getattr(self.runtime, "decision", None)
        if decision is not None:
            return "decision", decision, getattr(decision, "model", "decision")
        if client is not None and hasattr(client, "_decision_model"):
            return client._decision_model()
        return None, None, None

    def _d3_ready(self):
        d3 = getattr(self.runtime, "d3", None)
        return bool(d3 is not None and d3.ready)

    def _has_fresh_camera(self, robot_id):
        frames = getattr(self.runtime, "camera_frames", {}).get(robot_id)
        if frames is None:
            return False
        age = frames.frame_age_ms()
        return age is not None and age <= frames.max_age_ms

    async def _camera_image(self, robot_id):
        frames = getattr(self.runtime, "camera_frames", {}).get(robot_id)
        if frames is None:
            return [], None
        try:
            frame = await frames.latest_jpeg()
        except Exception as exc:
            log.info("face_emotion camera_frame_error robot=%s error=%s", robot_id, type(exc).__name__)
            return [], None
        if frame is None:
            return [], None
        jpeg, age_ms = frame
        return ["data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")], age_ms

    def _persona_label(self, robot_id, client):
        profiles = getattr(self.runtime, "persona_profiles", None) or {}
        style_id = None
        if client is not None:
            snap = getattr(client, "persona_snapshot", None) or {}
            style_id = snap.get("style_id") or snap.get("persona_id")
        if not style_id:
            style_id = self.runtime.robots[robot_id].persona_id
        profile = profiles.get(style_id)
        return (profile or {}).get("label") or style_id or "小安妮"

    def _mood_text(self, robot_id):
        inner = getattr(self.runtime, "inner_life", None)
        if inner is None:
            return ""
        try:
            return inner.idle_material(robot_id, public=False).get("mood") or ""
        except Exception:
            return ""

    def _is_busy_talking(self, robot_id, client):
        if client is None:
            return False
        if client.speech_active or client.turn_id or client.response_id:
            return True
        speech = getattr(client, "speech", None)
        if speech is not None and speech.output_active():
            return True
        last_activity = getattr(client, "_last_conversation_activity_t", None)
        if last_activity is not None and self.clock() - last_activity < self.speech_quiet:
            return True
        return False

    def _is_sleep_quiet(self, robot_id, client):
        if client is None:
            return False
        wake = getattr(client, "wake", None)
        if wake is None:
            return False
        sleep_at = getattr(wake, "last_sleep_command_t", None)
        return sleep_at is not None and self.clock() - sleep_at < SLEEP_QUIET_SECONDS

    def _actions_enabled(self):
        actions = getattr(self.runtime, "actions", None)
        return bool(actions is not None and actions.enabled)

    def _robot_actions(self, robot_id):
        actions = getattr(self.runtime, "actions", None)
        if actions is None:
            return (), {}
        return tuple(actions.allowed(robot_id)), actions.catalog_for(robot_id)

    def _spawn(self, coroutine):
        if len(self.tasks) >= MAX_TASKS:
            coroutine.close()
            return
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
