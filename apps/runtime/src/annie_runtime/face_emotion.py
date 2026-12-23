"""Per-robot facial emotion perception and multimodal brain expression service.

Runs asynchronously beside the real-time speech path (never awaited by PCM,
ASR, Realtime, or TTS). Uses the decision model (d3 with LiveKit camera frame
when ready, else DashScope decision) together with the main text model
(qwen3.8-flash) to:
1. Verify whether a real person is actually visible (no person -> honest empty
   frame, never hallucinating calm/focused speech or motion).
2. Perceive the person's facial emotion, capture the exact analyzed camera JPEG
   frame, and retain full face info + decision model match details.
3. Deliberate on how the robot should respond (observe, action, sound, speech,
   or a combination) and execute through ActionCoordinator and EventService.
4. Publish real-time ``emotion.perceived`` and ``emotion.output`` events for
   both the workbench (SSE/REST) and the external data screen (reb_display).
"""

import asyncio
import base64
import logging
import time
from collections import OrderedDict, deque
from urllib.parse import quote
from uuid import uuid4

from annie_adapters.decision import error_kind
from annie_brain.face_emotion import (
    EMOTIONS,
    INTENSITIES,
    BrainPlanStreamParser,
    apply_output_policy,
    build_emotion_speech_prompt,
    candidate_actions,
    dialogue_emotion_hint,
    emotion_brain_prompt,
    emotion_meta,
    emotion_vision_fallback_prompt,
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
TICK_SECONDS = 1.0
PERIODIC_SCAN_SECONDS = 5.0
DECISION_TIMEOUT_SECONDS = 5.0
LLM_TIMEOUT_SECONDS = 6.0
SLEEP_QUIET_SECONDS = 30 * 60
EMOTION_EVENT_TTL_MS = 12_000
DIALOGUE_HINT_TTL_SECONDS = 60.0
MAX_TASKS = 16
CAMERA_ROUTING_MODES = frozenset({"auto_active", "one_to_one"})
_TRANSIENT_TIMEOUT_ERRORS = frozenset({"TimeoutError", "ReadTimeout", "ConnectTimeout", "PoolTimeout"})


class FaceEmotionService:
    def __init__(
        self,
        runtime,
        *,
        llm=None,
        enabled=True,
        camera_routing_mode="auto_active",
        inject_into_dialogue=True,
        vlm_fallback_enabled=True,
        min_interval_seconds=5.0,
        change_interval_seconds=2.5,
        voice_cooldown_seconds=35.0,
        action_cooldown_seconds=10.0,
        speech_quiet_seconds=15.0,
        d3_min_confidence=0.45,
        person_min_confidence=0.6,
        use_camera_frame=True,
        clock=None,
        wall_clock=None,
    ):
        self.runtime = runtime
        self.llm = llm
        self.enabled = bool(enabled)
        mode = str(camera_routing_mode or "auto_active").strip().lower()
        self.camera_routing_mode = mode if mode in CAMERA_ROUTING_MODES else "auto_active"
        self.inject_into_dialogue = bool(inject_into_dialogue)
        self.vlm_fallback_enabled = bool(vlm_fallback_enabled)
        self.min_interval = float(min_interval_seconds)
        self.change_interval = float(change_interval_seconds)
        self.voice_cooldown = float(voice_cooldown_seconds)
        self.action_cooldown = float(action_cooldown_seconds)
        self.speech_quiet = float(speech_quiet_seconds)
        self.d3_min_confidence = float(d3_min_confidence)
        self.person_min_confidence = float(person_min_confidence)
        self.use_camera_frame = bool(use_camera_frame)
        self.clock = clock or time.monotonic
        self.wall_clock = wall_clock or (lambda: time.time_ns() // 1_000_000)

        robots = tuple(runtime.robots)
        self.locks = {robot_id: asyncio.Lock() for robot_id in robots}
        self._decision_sem = asyncio.Semaphore(3 if self.camera_routing_mode == "one_to_one" else 1)
        self.history = {robot_id: deque(maxlen=HISTORY_LIMIT) for robot_id in robots}
        self._frames = {robot_id: OrderedDict() for robot_id in robots}  # cycle_id -> jpeg bytes
        self.latest = dict.fromkeys(robots)
        self.presence = dict.fromkeys(robots, False)
        self.last_scan_at = dict.fromkeys(robots, -1e9)
        self.last_voice_at = dict.fromkeys(robots, -1e9)
        self.last_action_at = dict.fromkeys(robots, -1e9)
        self.last_raw_expr = dict.fromkeys(robots)
        self.last_emotion = dict.fromkeys(robots)
        self._hint_at = dict.fromkeys(robots, -1e9)
        self.event_cycles = {robot_id: {} for robot_id in robots}  # event_id -> cycle_id
        self.turn_cycles = {robot_id: {} for robot_id in robots}   # turn_id -> cycle_id
        self.stats = {
            robot_id: {
                "scans": 0,
                "perceived": 0,
                "no_person": 0,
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
        tick = min(TICK_SECONDS, max(0.25, self.min_interval / 2.0))
        while self.started:
            await asyncio.sleep(tick)
            if not self.started:
                return
            for robot_id in tuple(self.runtime.robots):
                self._maybe_schedule(robot_id, periodic=True)

    # ---- frames -----------------------------------------------------------------------
    def _save_frame(self, robot_id, cycle_id, jpeg_bytes):
        if not jpeg_bytes or robot_id not in self._frames:
            return None
        store = self._frames[robot_id]
        store[cycle_id] = jpeg_bytes
        store.move_to_end(cycle_id)
        self._prune_frames(robot_id, keep_cycle_id=cycle_id)
        return f"/api/robots/{quote(robot_id, safe='')}/face-emotion/frame/{quote(cycle_id, safe='')}"

    def _prune_frames(self, robot_id, *, keep_cycle_id=None):
        """Keep exact 1:1 frames for every record in history; drop only evicted cycles."""
        store = self._frames.get(robot_id)
        if not store:
            return
        keep = {item["cycle_id"] for item in self.history[robot_id]}
        if keep_cycle_id:
            keep.add(keep_cycle_id)
        for stale_id in [cid for cid in store if cid not in keep]:
            store.pop(stale_id, None)

    def frame_bytes(self, robot_id, cycle_id):
        if robot_id not in self._frames:
            raise KeyError(robot_id)
        return self._frames[robot_id].get(cycle_id)

    async def latest_frame_bytes(self, robot_id):
        if robot_id not in self._frames:
            raise KeyError(robot_id)
        latest = self.latest.get(robot_id)
        if latest and latest.get("cycle_id"):
            cached = self._frames[robot_id].get(latest["cycle_id"])
            if cached:
                return cached
        jpeg, _url, _age = await self._camera_frame(robot_id)
        return jpeg

    # ---- stream routing & hooks -------------------------------------------------------
    def _stream_key(self, robot_id):
        """Deduplication key for LiveKit camera streams shared across robots."""
        frames = getattr(self.runtime, "camera_frames", {}).get(robot_id)
        if frames is not None:
            room = getattr(frames, "room_name", None)
            source = getattr(frames, "source", None) or "camera"
            if room:
                return f"livekit:{room}:{source}"
            return f"camera:{id(frames)}"
        robot = self.runtime.robots.get(robot_id)
        owner = getattr(getattr(robot, "config", None), "livekit_room_of", None)
        if owner and owner in self.runtime.robots:
            owner_frames = getattr(self.runtime, "camera_frames", {}).get(owner)
            if owner_frames is not None:
                room = getattr(owner_frames, "room_name", None)
                source = getattr(owner_frames, "source", None) or "camera"
                return f"livekit:{room}:{source}" if room else f"camera:{id(owner_frames)}"
            return f"shared:{owner}"
        if any(
            getattr(getattr(r, "config", None), "livekit_room_of", None) == robot_id
            for r in self.runtime.robots.values()
        ):
            return f"shared:{robot_id}"
        return f"robot:{robot_id}"

    def _robot_head_state(self, robot_id):
        """Return (online: bool, active_for_ms: float) matching the workbench green dot."""
        devices = getattr(self.runtime, "audio_devices", None) or {}
        dev = devices.get(robot_id)
        if dev is None:
            return False, float("inf")
        try:
            current = (dev.snapshot().get("head") or {}).get("current")
        except Exception:
            return False, float("inf")
        if not isinstance(current, dict):
            return False, float("inf")
        age = current.get("active_for_ms")
        return True, float(age) if type(age) in (int, float) else float("inf")

    def _active_robot_for_stream(self, robot_id):
        """Resolve which robot owns background emotion perception for this stream."""
        if self.camera_routing_mode == "one_to_one":
            return robot_id, [robot_id], "one_to_one"
        key = self._stream_key(robot_id)
        members = [
            rid for rid, r in self.runtime.robots.items()
            if getattr(getattr(r, "config", None), "enabled", True)
            and self._stream_key(rid) == key
        ]
        if len(members) <= 1:
            return robot_id, members or [robot_id], "single_robot"
        online = []
        for rid in members:
            is_on, active_ms = self._robot_head_state(rid)
            if is_on:
                online.append((active_ms, rid))
        if online:
            online.sort(key=lambda item: item[0])
            return online[0][1], members, "head_online"
        # No board currently online: fall back to the primary stream owner (not borrowing via livekit_room_of).
        for rid in members:
            if not getattr(getattr(self.runtime.robots[rid], "config", None), "livekit_room_of", None):
                return rid, members, "fallback_owner"
        return members[0], members, "fallback_first"

    def routing_state(self, robot_id):
        key = self._stream_key(robot_id)
        active_id, members, reason = self._active_robot_for_stream(robot_id)
        return {
            "mode": self.camera_routing_mode,
            "mode_label": "一对一独立感知" if self.camera_routing_mode == "one_to_one" else "自动切视频流（跟随绿点）",
            "stream_key": key,
            "shared_robots": members,
            "active_robot_id": active_id,
            "is_active": active_id == robot_id,
            "reason": reason,
        }

    def on_head_changed(self, robot_id, kind):
        """Immediately shift shared-camera perception when the green-dot online robot changes."""
        if not self.enabled or not self.started or robot_id not in self.locks:
            return
        if self.camera_routing_mode != "auto_active":
            return
        active_id, members, _reason = self._active_robot_for_stream(robot_id)
        for rid in members:
            if rid != active_id:
                self.presence[rid] = False
                self.last_raw_expr[rid] = None
                self._hint_at[rid] = -1e9
                self._notify_dialogue(rid)
        log.info("face_emotion camera_route_switch trigger=%s(%s) active=%s group=%s",
                 robot_id, kind, active_id, ",".join(members))
        if active_id in self.locks and not self.locks[active_id].locked():
            self.last_scan_at[active_id] = -1e9
            self._maybe_schedule(active_id, periodic=True)

    def on_visual_update(self, robot_id):
        """Called non-blockingly when visualllm or visualdata face tracks arrive."""
        if not self.enabled or not self.started or robot_id not in self.locks:
            return
        self._maybe_schedule(robot_id, periodic=False)

    def _maybe_schedule(self, robot_id, *, periodic):
        if self.locks[robot_id].locked():
            return
        if self.camera_routing_mode == "auto_active":
            active_id, _members, _reason = self._active_robot_for_stream(robot_id)
            if active_id != robot_id:
                return
        monitor = self.runtime.room_monitors.get(robot_id)
        scene = monitor.emotion_scene() if monitor is not None else None
        now = self.clock()
        elapsed = now - self.last_scan_at[robot_id]

        # Explicit empty scene from visualllm: person left -> record once and stop.
        if scene is not None and not scene["person_present"]:
            if self.presence[robot_id]:
                self.presence[robot_id] = False
                self.last_raw_expr[robot_id] = None
                self._spawn(self._record_empty_with_frame(robot_id, scene["source"]))
            return

        has_person_scene = scene is not None and scene["person_present"]
        has_live_camera = self._has_fresh_camera(robot_id) and (self._d3_ready() or self._vlm_fallback_ready())
        if not has_person_scene and not has_live_camera:
            if self.presence[robot_id] and elapsed >= max(PERIODIC_SCAN_SECONDS, self.min_interval):
                self.presence[robot_id] = False
                self._note_no_person(robot_id, "visual_stale")
            return

        raw_expr = scene.get("raw_expression") if scene else None
        expr_changed = bool(raw_expr and raw_expr != self.last_raw_expr[robot_id])
        if periodic:
            if elapsed < self.min_interval:
                return
        else:
            needed = self.change_interval if expr_changed else self.min_interval
            if elapsed < needed:
                return
        self.last_raw_expr[robot_id] = raw_expr
        self._spawn(self.analyze_now(robot_id, manual=False))

    async def _record_empty_with_frame(self, robot_id, source):
        jpeg, _url, frame_age_ms = await self._camera_frame(robot_id) if self.use_camera_frame else (None, None, None)
        self._note_no_person(robot_id, source, jpeg=jpeg, frame_age_ms=frame_age_ms)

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
        is_manual_sim = bool(expression or scene_note)
        jpeg_bytes, image_data_url, frame_age_ms = (
            await self._camera_frame(robot_id)
            if (self.use_camera_frame and not is_manual_sim)
            else (None, None, None)
        )
        images = [image_data_url] if image_data_url else []

        if is_manual_sim:
            expr_clean = str(expression or "").strip()[:24] or None
            scene = {
                "person_present": True,
                "people_count": 1,
                "source": "manual_test",
                "subject": "面前这位朋友",
                "subject_known": False,
                "identity_confidence": None,
                "is_gaze_target": True,
                "position": "在面前（模拟测试）",
                "action": None,
                "action_detail": None,
                "holding": None,
                "raw_expression": expr_clean,
                "person_action": None,
                "scene_summary": str(scene_note or "").strip()[:260]
                or (f"画面中面前这位朋友表情：{expr_clean}" if expr_clean else "手动测试触发画面"),
                "visitor_names": [],
                "faces": [{
                    "label": "面前这位朋友", "known": False, "identity_confidence": None,
                    "gaze": True, "position": "在面前（模拟测试）", "action": None,
                    "action_detail": None, "holding": None, "raw_expression": expr_clean,
                    "bbox": None,
                }],
                "age_ms": 0,
            }
        elif live_scene is not None and not live_scene["person_present"]:
            # Visual observations explicitly report no clear foreground person: never call d3/LLM or hallucinate.
            far_count = int(live_scene.get("far_people_count") or 0)
            note = (
                "画面近处没有人（远处看不清的身影已忽略）。"
                if far_count > 0
                else "当前画面里没有人。"
            )
            return self._finish_no_person(
                robot_id, cycle_id, source=live_scene["source"],
                note=note,
                jpeg=jpeg_bytes, frame_age_ms=frame_age_ms,
                manual=manual, started=started,
                face_info=self._build_face_info(live_scene),
            )
        elif live_scene is not None and live_scene["person_present"]:
            scene = live_scene
        elif images:
            scene = {
                "person_present": True,
                "people_count": 1,
                "source": "livekit_camera",
                "subject": "面前这位朋友",
                "subject_known": False,
                "identity_confidence": None,
                "is_gaze_target": True,
                "position": "镜头画面中",
                "action": None,
                "action_detail": None,
                "holding": None,
                "raw_expression": None,
                "person_action": None,
                "scene_summary": "摄像头实时画面",
                "visitor_names": [],
                "faces": [],
                "age_ms": frame_age_ms,
            }
        else:
            return self._finish_no_person(
                robot_id, cycle_id, source="no_person",
                note="当前画面里没有人或摄像头尚未收到新画面。",
                jpeg=None, frame_age_ms=None, manual=manual, started=started,
            )

        client = self.runtime.realtime.get(robot_id)
        persona_label = self._persona_label(robot_id, client)
        mood_text = self._mood_text(robot_id)
        busy_talking = self._is_busy_talking(robot_id, client)
        sleep_quiet = self._is_sleep_quiet(robot_id, client)
        allowed, catalog = self._robot_actions(robot_id)
        action_choices = candidate_actions(allowed, catalog)

        # When d3 is offline and we have a real LiveKit camera JPEG + multimodal qwen3.8-flash,
        # inspect the actual photo directly even when observations_v1 claimed someone is present:
        # local visualllm can mistake empty chairs/coats/mannequin heads for people, whereas
        # text-only decision-model-preview cannot see the photo to reject that false positive.
        if not is_manual_sim and images and not self._d3_ready() and self._vlm_fallback_ready():
            return await self._analyze_with_vlm_fallback(
                robot_id, cycle_id, client=client, scene=scene,
                jpeg_bytes=jpeg_bytes, images=images, frame_age_ms=frame_age_ms,
                persona_label=persona_label, mood_text=mood_text,
                busy_talking=busy_talking, sleep_quiet=sleep_quiet,
                allowed=allowed, catalog=catalog, action_choices=action_choices,
                fallback_from="d3_offline",
                manual=manual, force_output=force_output, started=started,
            )

        # Stage 1: Decision model (d3 with camera JPEG when available, else DashScope decision)
        require_image_judge = scene["source"] == "livekit_camera"
        decision_hint, decision_detail = await self._run_decision(
            robot_id, client, scene, images, persona_label, mood_text, busy_talking,
            action_choices, catalog, require_image_judge=require_image_judge,
        )
        decision_model = decision_detail.get("model") if decision_hint is not None else None
        decision_ms = decision_detail.get("latency_ms")

        # Hard stop #1: whenever we have a real camera frame (or camera-only source) and the
        # visual decision model returned no verdict (e.g. ReadTimeout / error), NEVER fall
        # through to blind text-only Stage-2 LLM (which cannot see the photo and would hallucinate
        # on stale observations_v1 text).
        if not is_manual_sim and decision_hint is None and (require_image_judge or images):
            err = decision_detail.get("error") or "d3_unavailable"
            is_timeout = err in _TRANSIENT_TIMEOUT_ERRORS
            if self._vlm_fallback_ready() and images and (manual or not is_timeout):
                return await self._analyze_with_vlm_fallback(
                    robot_id, cycle_id, client=client, scene=scene,
                    jpeg_bytes=jpeg_bytes, images=images, frame_age_ms=frame_age_ms,
                    persona_label=persona_label, mood_text=mood_text,
                    busy_talking=busy_talking, sleep_quiet=sleep_quiet,
                    allowed=allowed, catalog=catalog, action_choices=action_choices,
                    fallback_from=err,
                    manual=manual, force_output=force_output, started=started,
                )
            if not manual and is_timeout and self.presence.get(robot_id):
                # Transient d3 jitter while someone is already active: keep current screen steady
                # and retry on the next tick instead of flashing errors or hallucinating output.
                return None
            return self._finish_no_person(
                robot_id, cycle_id, source=scene["source"],
                note=f"视觉决策模型暂未返回（{err}），本次跳过识别。",
                jpeg=jpeg_bytes, frame_age_ms=frame_age_ms, manual=manual, started=started,
                decision_detail=decision_detail,
                face_info=self._build_face_info(scene, person_present=False),
                model_label=decision_detail.get("model"),
                emit_on_repeat=manual,
            )

        # Hard stop #2: decision model explicitly says no person / unclear face -> 画面无人就无人!
        if decision_hint is not None and not decision_hint.get("person_visible", True) and not is_manual_sim:
            conf = decision_hint.get("has_person_confidence")
            conf_text = f"（判定置信度 {round(conf * 100)}%）" if type(conf) in (int, float) else ""
            return self._finish_no_person(
                robot_id, cycle_id, source=scene["source"],
                note=f"画面里没有人{conf_text}。",
                jpeg=jpeg_bytes, frame_age_ms=frame_age_ms, manual=manual, started=started,
                decision_detail=decision_detail,
                face_info=self._build_face_info(scene, person_present=False),
                model_label=decision_model,
                emit_on_repeat=manual,
            )

        self.presence[robot_id] = True
        self.stats[robot_id]["perceived"] += 1
        frame_url = self._save_frame(robot_id, cycle_id, jpeg_bytes)

        # Stage 1 done (~0.5s): store initial record & push frame + face_info + decision match immediately!
        raw_emotion = (
            decision_hint["emotion"] if decision_hint is not None
            else normalize_emotion(scene.get("raw_expression") or scene.get("scene_summary"))
        )
        raw_intensity = (decision_hint or {}).get("intensity") or "moderate"
        confidence = (decision_hint or {}).get("confidence")
        init_meta = emotion_meta(raw_emotion)
        visitor_names = scene.get("visitor_names") or []
        face_info = self._build_face_info(scene, person_present=True)
        now = self.clock()
        can_speak = (
            client is not None and client.ready and not sleep_quiet
            and (force_output or (not busy_talking and now - self.last_voice_at[robot_id] >= self.voice_cooldown))
        )
        can_action = bool(
            allowed and (force_output or (now - self.last_action_at[robot_id]) >= self.action_cooldown)
        )

        record_ts = self.wall_clock()
        record = {
            "cycle_id": cycle_id,
            "robot_id": robot_id,
            "room_id": self.runtime.robots[robot_id].config.room_id,
            "ts_ms": record_ts,
            "person_present": True,
            "people_count": scene.get("people_count", 1),
            "source": scene.get("source", "unknown"),
            "subject": scene.get("subject") or "面前这位朋友",
            "display_subject": sanitize_subject_for_display(scene.get("subject")),
            "raw_expression": scene.get("raw_expression"),
            "emotion": raw_emotion,
            "emotion_label": init_meta["label"],
            "emoji": init_meta["emoji"],
            "intensity": raw_intensity,
            "intensity_label": INTENSITIES.get(raw_intensity, "明显"),
            "confidence": confidence,
            "has_image": bool(jpeg_bytes),
            "frame_age_ms": frame_age_ms,
            "frame_url": frame_url,
            "frame_ts_ms": record_ts if frame_url else None,
            "face_info": face_info,
            "decision_detail": decision_detail,
            "llm_detail": None,
            "perception_text": "",
            "display_perception_text": "",
            "thinking_text": "",
            "display_thinking_text": "",
            "output_mode": "observe",
            "output_mode_label": "实时思考中" if self.llm is not None else "处理中",
            "channels": [],
            "output_text": "",
            "display_output_text": "",
            "reply_tone": "",
            "display_reply_tone": "",
            "dialogue_injected": False,
            "action_script": None,
            "action_name": None,
            "action_status": "none",
            "expression": init_meta.get("expression") or "中",
            "sound_cue": None,
            "speech_intent": None,
            "speech_status": "none",
            "speech_reason": None,
            "speech_text": None,
            "turn_id": None,
            "gate_reason": None,
            "model": decision_model,
            "decision_model": decision_model,
            "llm_model": getattr(self.llm, "model", None) if self.llm is not None else None,
            "decision_ms": decision_ms,
            "llm_ms": None,
            "latency_ms": round((self.clock() - started) * 1000, 1),
            "stage": "streaming" if self.llm is not None else "perceived",
        }
        self._store(robot_id, record)
        self._emit_stream_init(robot_id, record)

        # Stage 2: Main LLM streams plain-language perception -> thinking -> output -> compact plan
        emitted_perceived_key = None

        def on_delta(field, delta, full_text, done):
            nonlocal emitted_perceived_key
            key = "reply_tone" if field == "tone" else f"{field}_text"
            dkey = "display_reply_tone" if field == "tone" else f"display_{field}_text"
            clean_full = sanitize_text_for_display(full_text, visitor_names)
            clean_delta = sanitize_text_for_display(delta, visitor_names)
            record[key] = full_text
            record[dkey] = clean_full
            record["ts_ms"] = self.wall_clock()
            self._emit_delta(
                robot_id, record,
                field=field, delta=delta, display_delta=clean_delta,
                text=full_text, display_text=clean_full, done=done,
            )
            if field == "perception" and done and emitted_perceived_key is None and full_text.strip():
                record["latency_ms"] = round((self.clock() - started) * 1000, 1)
                emitted_perceived_key = (
                    record["emotion"], record["emotion_label"], record["display_perception_text"],
                )
                self._emit_perceived(robot_id, record)

        plan, llm_detail = await self._run_brain_llm(
            robot_id, scene, decision_hint, persona_label, mood_text, busy_talking,
            action_choices, allowed, can_speak, can_action=can_action, on_delta=on_delta,
        )
        llm_model = llm_detail.get("model") if plan is not None else None
        llm_ms = llm_detail.get("latency_ms")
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
            decision_emotion=(decision_hint or {}).get("emotion"),
            force_output=force_output,
        )

        emo_meta = emotion_meta(gated["emotion"])
        record.update({
            "ts_ms": self.wall_clock(),
            "emotion": gated["emotion"],
            "emotion_label": gated.get("emotion_label") or emo_meta["label"],
            "emoji": emo_meta["emoji"],
            "intensity": gated.get("intensity", "moderate"),
            "intensity_label": INTENSITIES.get(gated.get("intensity", "moderate"), "明显"),
            "llm_detail": llm_detail,
            "perception_text": gated["perception_text"],
            "display_perception_text": sanitize_text_for_display(gated["perception_text"], visitor_names),
            "thinking_text": gated["thinking_text"],
            "display_thinking_text": sanitize_text_for_display(gated["thinking_text"], visitor_names),
            "output_mode": gated["output_mode"],
            "output_mode_label": gated["output_mode_label"],
            "channels": list(gated["channels"]),
            "output_text": gated["output_text"],
            "display_output_text": sanitize_text_for_display(gated["output_text"], visitor_names),
            "reply_tone": gated["reply_tone"],
            "display_reply_tone": sanitize_text_for_display(gated["reply_tone"], visitor_names),
            "action_script": gated.get("action_script"),
            "action_name": gated.get("action_name"),
            "expression": gated.get("expression"),
            "sound_cue": gated.get("sound_cue"),
            "speech_intent": gated.get("speech_intent"),
            "gate_reason": gated.get("gate_reason"),
            "model": model_label,
            "decision_model": decision_model,
            "llm_model": llm_model,
            "decision_ms": decision_ms,
            "llm_ms": llm_ms,
            "latency_ms": perceive_ms,
            "stage": "perceived",
        })

        self.last_emotion[robot_id] = record["emotion"]
        self._hint_at[robot_id] = self.clock()
        record["dialogue_injected"] = self._notify_dialogue(robot_id)
        final_perceived_key = (
            record["emotion"], record["emotion_label"], record["display_perception_text"],
        )
        if emitted_perceived_key != final_perceived_key:
            self._emit_perceived(robot_id, record)

        await self._execute_output(robot_id, client, record, force_output=force_output)
        record["latency_ms"] = round((self.clock() - started) * 1000, 1)
        record["stage"] = "executed"
        self._emit_output(robot_id, record, stage="executed")

        dec_emo = (decision_detail.get("emotion") or {}).get("choice")
        log.info(
            "face_emotion robot=%s cycle=%s source=%s image=%s dec_emo=%s(%s) emotion=%s(%s) "
            "mode=%s action=%s(%s) speech=%s model=%s d3_ms=%s ttft_ms=%s llm_ms=%s latency_ms=%s",
            robot_id, cycle_id, record["source"], record["has_image"],
            dec_emo, record["confidence"], record["emotion"], record["intensity"],
            record["output_mode"], record["action_script"], record["action_status"],
            record["speech_status"], record["model"], decision_ms,
            llm_detail.get("ttft_ms"), llm_ms, record["latency_ms"],
        )
        return record

    async def _analyze_with_vlm_fallback(
        self, robot_id, cycle_id, *, client, scene, jpeg_bytes, images, frame_age_ms,
        persona_label, mood_text, busy_talking, sleep_quiet, allowed, catalog, action_choices,
        fallback_from, manual, force_output, started,
    ):
        """d3-offline automatic vision fallback using multimodal qwen3.8-flash (enable_thinking=False).

        Reads the real LiveKit camera JPEG in a single streaming pass:
        - Empty frame -> outputs one line `无人：...` and stops immediately (zero person card flash).
        - Person visible -> streams 感知/思考/输出/语气 live + populates face_info, decision_detail,
          real actions, proactive speech, and real-time dialogue tone injection.
        """
        vlm_model = getattr(self.llm, "model", None) or "qwen3.8-flash"
        vlm_label = f"{vlm_model}（看图兜底）"
        now = self.clock()
        can_speak = (
            client is not None and client.ready and not sleep_quiet
            and (force_output or (not busy_talking and now - self.last_voice_at[robot_id] >= self.voice_cooldown))
        )
        can_action = bool(
            allowed and (force_output or (now - self.last_action_at[robot_id]) >= self.action_cooldown)
        )
        system, user = emotion_vision_fallback_prompt(
            persona_label=persona_label,
            mood_text=mood_text,
            busy_talking=busy_talking,
            actions=action_choices,
            can_speak=can_speak,
            can_action=can_action,
            last_emotion=self.last_emotion[robot_id],
        )

        vlm_started = self.clock()
        llm_detail = {
            "model": vlm_model, "latency_ms": None, "ttft_ms": None, "streamed": False,
            "used_fallback": True, "error": None, "vision_fallback": True,
            "fallback_from": fallback_from,
            "emotion": None, "emotion_label": None, "output_mode": None,
            "action_script": None, "sound_cue": None, "speech_intent": None,
        }
        decision_detail = {
            "judge": "vlm_fallback", "model": vlm_label, "latency_ms": None,
            "used_image": True, "error": None, "fallback_from": fallback_from,
            "has_person": None, "emotion": None, "intensity": None,
            "output_mode": None, "action_script": None, "raw_answers": None,
        }
        record = None
        record_started = False
        frame_url = None
        visitor_names = scene.get("visitor_names") or []

        def ensure_record_started():
            nonlocal record, record_started, frame_url
            if record_started:
                return
            record_started = True
            self.presence[robot_id] = True
            self.stats[robot_id]["perceived"] += 1
            frame_url = self._save_frame(robot_id, cycle_id, jpeg_bytes)
            record_ts = self.wall_clock()
            init_meta = emotion_meta("neutral")
            record = {
                "cycle_id": cycle_id,
                "robot_id": robot_id,
                "room_id": self.runtime.robots[robot_id].config.room_id,
                "ts_ms": record_ts,
                "person_present": True,
                "people_count": 1,
                "source": scene.get("source", "livekit_camera"),
                "subject": "面前这位朋友",
                "display_subject": "面前这位朋友",
                "raw_expression": None,
                "emotion": None,
                "emotion_label": "识别中",
                "emoji": "👀",
                "intensity": "moderate",
                "intensity_label": "明显",
                "confidence": None,
                "has_image": bool(jpeg_bytes),
                "frame_age_ms": frame_age_ms,
                "frame_url": frame_url,
                "frame_ts_ms": record_ts if frame_url else None,
                "face_info": self._build_face_info(scene, person_present=True),
                "decision_detail": decision_detail,
                "llm_detail": llm_detail,
                "perception_text": "",
                "display_perception_text": "",
                "thinking_text": "",
                "display_thinking_text": "",
                "output_mode": "observe",
                "output_mode_label": "看图思考中",
                "channels": [],
                "output_text": "",
                "display_output_text": "",
                "reply_tone": "",
                "display_reply_tone": "",
                "dialogue_injected": False,
                "action_script": None,
                "action_name": None,
                "action_status": "none",
                "expression": init_meta.get("expression") or "中",
                "sound_cue": None,
                "speech_intent": None,
                "speech_status": "none",
                "speech_reason": None,
                "speech_text": None,
                "turn_id": None,
                "gate_reason": None,
                "model": vlm_label,
                "decision_model": vlm_label,
                "llm_model": vlm_model,
                "decision_ms": None,
                "llm_ms": None,
                "latency_ms": round((self.clock() - started) * 1000, 1),
                "stage": "streaming",
            }
            self._store(robot_id, record)
            self._emit_stream_init(robot_id, record)

        def on_delta(field, delta, full_text, done):
            ensure_record_started()
            key = "reply_tone" if field == "tone" else f"{field}_text"
            dkey = "display_reply_tone" if field == "tone" else f"display_{field}_text"
            clean_full = sanitize_text_for_display(full_text, visitor_names)
            clean_delta = sanitize_text_for_display(delta, visitor_names)
            record[key] = full_text
            record[dkey] = clean_full
            record["ts_ms"] = self.wall_clock()
            self._emit_delta(
                robot_id, record,
                field=field, delta=delta, display_delta=clean_delta,
                text=full_text, display_text=clean_full, done=done,
            )

        parser = BrainPlanStreamParser()
        stream_fn = getattr(self.llm, "stream_complete", None)
        raw = ""
        err = None
        try:
            async with asyncio.timeout(LLM_TIMEOUT_SECONDS + 1.5):
                if callable(stream_fn):
                    llm_detail["streamed"] = True
                    async for chunk in stream_fn(system, user, max_tokens=420, images=images):
                        if llm_detail["ttft_ms"] is None:
                            llm_detail["ttft_ms"] = round((self.clock() - vlm_started) * 1000, 1)
                        for field, delta, full_text, done in parser.feed(chunk):
                            on_delta(field, delta, full_text, done)
                    for field, delta, full_text, done in parser.finish():
                        on_delta(field, delta, full_text, done)
                    raw = parser.raw
                else:
                    raw = await self.llm.complete(system, user, max_tokens=420, images=images)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err = error_kind(exc)
            raw = parser.raw
            log.info("face_emotion vlm_fallback failed robot=%s model=%s error=%s",
                     robot_id, vlm_model, err)

        vlm_ms = round((self.clock() - vlm_started) * 1000, 1)
        llm_detail["latency_ms"] = vlm_ms
        decision_detail["latency_ms"] = vlm_ms

        plan = parse_brain_plan(raw, allowed_actions=allowed) if raw else None
        if plan is None:
            final_err = err or "invalid_vlm_output"
            llm_detail["error"] = final_err
            decision_detail["error"] = final_err
            self.stats[robot_id]["llm_failures"] += 1
            self.stats[robot_id]["last_error"] = f"vlm:{final_err}"
            if record_started and record is not None:
                # Roll back partial streamed record if it never resolved cleanly.
                self.history[robot_id].remove(record)
                self.latest[robot_id] = self.history[robot_id][0] if self.history[robot_id] else None
            return self._finish_no_person(
                robot_id, cycle_id, source="livekit_camera",
                note=f"视觉看图兜底暂未返回（{final_err}），无法确认画面里是否有人。",
                jpeg=jpeg_bytes, frame_age_ms=frame_age_ms, manual=manual, started=started,
                decision_detail=decision_detail,
                face_info=self._build_face_info(scene, person_present=False),
                model_label=vlm_label,
                emit_on_repeat=manual,
            )

        if plan.get("person_visible") is False:
            conf = plan.get("confidence")
            decision_detail["has_person"] = {"choice": "no", "confidence": conf, "probabilities": {}}
            decision_detail["emotion"] = {
                "choice": "none", "label": "无人/看不清", "emoji": "👀",
                "confidence": conf, "top": [],
            }
            return self._finish_no_person(
                robot_id, cycle_id, source=scene.get("source", "livekit_camera"),
                note=plan.get("no_person_note") or "画面里没有人。",
                jpeg=jpeg_bytes, frame_age_ms=frame_age_ms, manual=manual, started=started,
                decision_detail=decision_detail,
                face_info=self._build_face_info(scene, person_present=False),
                model_label=vlm_label,
                emit_on_repeat=manual,
            )

        # Person confirmed by VLM fallback!
        ensure_record_started()
        vlm_conf = plan.get("confidence")
        emo_meta = emotion_meta(plan["emotion"])
        people_count = plan.get("people_count") or 1
        pos = plan.get("position") or "镜头画面中"
        face_act = plan.get("face_action")
        raw_expr = plan.get("raw_expression")
        known_subj = bool(scene.get("subject_known") and scene.get("subject"))
        subj_label = scene["subject"] if known_subj else "面前这位朋友"
        enriched_scene = {
            **scene,
            "person_present": True,
            "people_count": people_count,
            "subject": subj_label,
            "subject_known": known_subj,
            "position": pos,
            "action": face_act,
            "action_detail": face_act,
            "raw_expression": raw_expr,
            "scene_summary": plan["perception_text"],
            "faces": [{
                "label": subj_label, "known": known_subj,
                "identity_confidence": scene.get("identity_confidence") if known_subj else None,
                "gaze": True, "position": pos, "action": face_act,
                "action_detail": face_act, "holding": scene.get("holding"),
                "raw_expression": raw_expr, "bbox": None,
            }],
        }
        face_info = self._build_face_info(enriched_scene, person_present=True)
        int_choice = plan.get("intensity") or "moderate"
        mode_choice = plan.get("output_mode") or "observe"
        act_choice = plan.get("action_script")
        act_name = ((catalog or {}).get(act_choice) or {}).get("name") if act_choice else None

        decision_detail.update({
            "has_person": {"choice": "yes", "confidence": vlm_conf, "probabilities": {}},
            "emotion": {
                "choice": plan["emotion"],
                "label": emo_meta["label"],
                "emoji": emo_meta["emoji"],
                "confidence": vlm_conf,
                "top": ([{"id": plan["emotion"], "label": emo_meta["label"],
                          "emoji": emo_meta["emoji"], "prob": vlm_conf}]
                        if type(vlm_conf) in (int, float) else []),
            },
            "intensity": {"choice": int_choice, "label": INTENSITIES.get(int_choice, int_choice), "confidence": None},
            "output_mode": {"choice": mode_choice, "label": output_mode_meta(mode_choice)["label"], "confidence": None},
            "action_script": ({"choice": act_choice, "name": act_name, "confidence": None} if act_choice else None),
        })
        llm_detail.update({
            "used_fallback": False,
            "error": f"partial:{err}" if err else None,
            "emotion": plan["emotion"],
            "emotion_label": plan["emotion_label"],
            "output_mode": plan["output_mode"],
            "action_script": plan.get("action_script"),
            "sound_cue": plan.get("sound_cue"),
            "speech_intent": plan.get("speech_intent"),
        })

        now2 = self.clock()
        gated = apply_output_policy(
            plan,
            allowed_actions=allowed,
            catalog=catalog,
            actions_enabled=self._actions_enabled(),
            can_voice=bool(client is not None and client.ready),
            busy_talking=busy_talking,
            sleep_quiet=sleep_quiet,
            voice_cooldown=(now2 - self.last_voice_at[robot_id]) < self.voice_cooldown,
            action_cooldown=(now2 - self.last_action_at[robot_id]) < self.action_cooldown,
            confidence=vlm_conf,
            min_confidence=self.d3_min_confidence,
            force_output=force_output,
        )
        final_meta = emotion_meta(gated["emotion"])
        perceive_ms = round((self.clock() - started) * 1000, 1)
        record.update({
            "ts_ms": self.wall_clock(),
            "people_count": people_count,
            "raw_expression": raw_expr,
            "emotion": gated["emotion"],
            "emotion_label": gated.get("emotion_label") or final_meta["label"],
            "emoji": final_meta["emoji"],
            "intensity": gated.get("intensity", "moderate"),
            "intensity_label": INTENSITIES.get(gated.get("intensity", "moderate"), "明显"),
            "confidence": vlm_conf,
            "face_info": face_info,
            "decision_detail": decision_detail,
            "llm_detail": llm_detail,
            "perception_text": gated["perception_text"],
            "display_perception_text": sanitize_text_for_display(gated["perception_text"], visitor_names),
            "thinking_text": gated["thinking_text"],
            "display_thinking_text": sanitize_text_for_display(gated["thinking_text"], visitor_names),
            "output_mode": gated["output_mode"],
            "output_mode_label": gated["output_mode_label"],
            "channels": list(gated["channels"]),
            "output_text": gated["output_text"],
            "display_output_text": sanitize_text_for_display(gated["output_text"], visitor_names),
            "reply_tone": gated["reply_tone"],
            "display_reply_tone": sanitize_text_for_display(gated["reply_tone"], visitor_names),
            "action_script": gated.get("action_script"),
            "action_name": gated.get("action_name"),
            "expression": gated.get("expression"),
            "sound_cue": gated.get("sound_cue"),
            "speech_intent": gated.get("speech_intent"),
            "gate_reason": gated.get("gate_reason"),
            "model": vlm_label,
            "decision_model": vlm_label,
            "llm_model": vlm_model,
            "decision_ms": vlm_ms,
            "llm_ms": vlm_ms,
            "latency_ms": perceive_ms,
            "stage": "perceived",
        })

        self.last_emotion[robot_id] = record["emotion"]
        self._hint_at[robot_id] = self.clock()
        record["dialogue_injected"] = self._notify_dialogue(robot_id)
        self._emit_perceived(robot_id, record)

        await self._execute_output(robot_id, client, record, force_output=force_output)
        record["latency_ms"] = round((self.clock() - started) * 1000, 1)
        record["stage"] = "executed"
        self._emit_output(robot_id, record, stage="executed")

        log.info(
            "face_emotion robot=%s cycle=%s source=livekit_camera(vlm_fallback:%s) image=True "
            "emotion=%s(%s) conf=%s mode=%s action=%s(%s) speech=%s model=%s ttft_ms=%s latency_ms=%s",
            robot_id, cycle_id, fallback_from, record["emotion"], record["intensity"], vlm_conf,
            record["output_mode"], record["action_script"], record["action_status"],
            record["speech_status"], vlm_label, llm_detail.get("ttft_ms"), record["latency_ms"],
        )
        return record

    def _finish_no_person(
        self, robot_id, cycle_id, *, source, note, jpeg, frame_age_ms, manual, started,
        decision_detail=None, face_info=None, model_label=None, emit_on_repeat=True,
    ):
        was_present = self.presence[robot_id]
        self.presence[robot_id] = False
        self.last_raw_expr[robot_id] = None
        if self._hint_at[robot_id] > 0:
            self._hint_at[robot_id] = -1e9
            self._notify_dialogue(robot_id)
        self.stats[robot_id]["no_person"] += 1
        latency_ms = round((self.clock() - started) * 1000, 1)

        # On background repeats while already idle, refresh the latest empty record in place
        # under its EXISTING cycle_id so empty-room scans never evict real historical frames.
        latest = self.latest.get(robot_id)
        if not manual and not was_present and latest is not None and not latest["person_present"]:
            now_ms = self.wall_clock()
            reused_id = latest["cycle_id"]
            frame_url = self._save_frame(robot_id, reused_id, jpeg) if jpeg else latest.get("frame_url")
            latest.update({
                "ts_ms": now_ms,
                "source": source,
                "has_image": bool(jpeg),
                "frame_age_ms": frame_age_ms,
                "frame_url": frame_url,
                "frame_ts_ms": now_ms if jpeg else latest.get("frame_ts_ms"),
                "perception_text": note,
                "display_perception_text": note,
                "decision_detail": decision_detail or latest.get("decision_detail"),
                "face_info": face_info or latest.get("face_info"),
                "model": model_label or latest.get("model"),
                "latency_ms": latency_ms,
            })
            if emit_on_repeat:
                self._emit_perceived(robot_id, latest)
            return None

        if not manual and not was_present and latest is not None:
            return None

        frame_url = self._save_frame(robot_id, cycle_id, jpeg) if jpeg else None
        record = self._empty_record(
            robot_id, cycle_id, source=source, note=note,
            has_image=bool(jpeg), frame_age_ms=frame_age_ms, frame_url=frame_url,
            decision_detail=decision_detail, face_info=face_info,
            model_label=model_label, latency_ms=latency_ms,
        )
        self._store(robot_id, record)
        self._emit_perceived(robot_id, record)
        log.info("face_emotion_no_person robot=%s cycle=%s source=%s image=%s model=%s latency_ms=%s",
                 robot_id, cycle_id, source, bool(jpeg), model_label, latency_ms)
        return record if manual else None

    async def _run_decision(self, robot_id, client, scene, images, persona_label,
                            mood_text, busy_talking, action_choices, catalog,
                            *, require_image_judge=False):
        judge, decision_client, model = self._decision_client(client)
        base_detail = {
            "judge": judge, "model": model, "latency_ms": None,
            "used_image": False, "error": None,
            "has_person": None, "emotion": None, "intensity": None,
            "output_mode": None, "action_script": None, "raw_answers": None,
        }
        if decision_client is None:
            base_detail["error"] = "not_configured"
            return None, base_detail
        if require_image_judge and judge != "d3":
            base_detail["error"] = "d3_not_ready"
            return None, base_detail

        use_images = images if judge == "d3" and images else []
        base_detail["used_image"] = bool(use_images)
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
        started = self.clock()
        try:
            async with self._decision_sem:
                async with asyncio.timeout(DECISION_TIMEOUT_SECONDS + 0.5):
                    answers = await decision_client.ask(
                        state, questions, timeout=DECISION_TIMEOUT_SECONDS,
                        **({"images": use_images} if use_images else {}),
                    )
            latency_ms = round((self.clock() - started) * 1000, 1)
            base_detail["latency_ms"] = latency_ms
            parsed = parse_decision_answers(
                answers, allowed_actions=tuple(action_choices),
                catalog=catalog, person_min_confidence=self.person_min_confidence,
            )
            if parsed is None:
                base_detail["error"] = "invalid_answer"
                return None, base_detail
            raw_emo = parsed.get("raw_emotion_choice")
            emo_meta = (
                {"label": "无人/看不清", "emoji": "👀"} if raw_emo == "none"
                else emotion_meta(parsed["emotion"])
            )
            base_detail["has_person"] = {
                "choice": parsed.get("has_person_choice"),
                "confidence": parsed.get("has_person_confidence"),
                "probabilities": parsed.get("has_person_probs") or {},
            }
            base_detail["emotion"] = {
                "choice": raw_emo or parsed["emotion"],
                "label": emo_meta["label"],
                "emoji": emo_meta["emoji"],
                "confidence": parsed.get("confidence"),
                "top": parsed.get("top_emotions") or [],
            }
            if parsed.get("person_visible", True):
                int_choice = parsed.get("intensity", "moderate")
                mode_choice = parsed.get("output_mode", "observe")
                base_detail["intensity"] = {
                    "choice": int_choice,
                    "label": INTENSITIES.get(int_choice, int_choice),
                    "confidence": parsed.get("intensity_confidence"),
                }
                base_detail["output_mode"] = {
                    "choice": mode_choice,
                    "label": output_mode_meta(mode_choice)["label"],
                    "confidence": parsed.get("output_mode_confidence"),
                }
                base_detail["action_script"] = {
                    "choice": parsed.get("action_script") or "none",
                    "name": parsed.get("action_name"),
                    "confidence": parsed.get("action_confidence"),
                }
            base_detail["raw_answers"] = parsed.get("raw_answers")
            return parsed, base_detail
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err = error_kind(exc)
            latency_ms = round((self.clock() - started) * 1000, 1)
            base_detail["latency_ms"] = latency_ms
            base_detail["error"] = err
            self.stats[robot_id]["decision_failures"] += 1
            self.stats[robot_id]["last_error"] = f"decision:{err}"
            # Transient slowness on a background image check must not knock d3 offline
            # for live voice turns (realtime.py uses the same rule for look decisions).
            if (judge == "d3" and err not in _TRANSIENT_TIMEOUT_ERRORS
                    and getattr(self.runtime, "d3", None) is not None):
                self.runtime.d3.failed(err)
            log.info("face_emotion decision failed robot=%s model=%s error=%s latency_ms=%s",
                     robot_id, model, err, latency_ms)
            return None, base_detail

    async def _run_brain_llm(self, robot_id, scene, decision_hint, persona_label, mood_text,
                             busy_talking, action_choices, allowed, can_speak, *,
                             can_action=True, on_delta=None):
        detail = {
            "model": getattr(self.llm, "model", None) if self.llm is not None else None,
            "latency_ms": None, "ttft_ms": None, "streamed": False,
            "used_fallback": True, "error": None,
            "emotion": None, "emotion_label": None, "output_mode": None,
            "action_script": None, "sound_cue": None, "speech_intent": None,
        }
        if self.llm is None:
            detail["error"] = "not_configured"
            return None, detail
        started = self.clock()
        model = detail["model"] or "llm"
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
            can_action=can_action,
        )
        stream_fn = getattr(self.llm, "stream_complete", None)
        parser = BrainPlanStreamParser()
        try:
            async with asyncio.timeout(LLM_TIMEOUT_SECONDS):
                if callable(stream_fn):
                    detail["streamed"] = True
                    async for chunk in stream_fn(system, user, max_tokens=380):
                        if detail["ttft_ms"] is None:
                            detail["ttft_ms"] = round((self.clock() - started) * 1000, 1)
                        events = parser.feed(chunk)
                        if on_delta is not None:
                            for field, delta, full_text, done in events:
                                on_delta(field, delta, full_text, done)
                    if on_delta is not None:
                        for field, delta, full_text, done in parser.finish():
                            on_delta(field, delta, full_text, done)
                    else:
                        parser.finish()
                    raw = parser.raw
                else:
                    raw = await self.llm.complete(system, user, max_tokens=380)
            detail["latency_ms"] = round((self.clock() - started) * 1000, 1)
            parsed = parse_brain_plan(raw, allowed_actions=allowed, decision_hint=decision_hint)
            if parsed is None:
                detail["error"] = "invalid_json"
                self.stats[robot_id]["llm_failures"] += 1
                self.stats[robot_id]["last_error"] = "llm:invalid_json"
                return None, detail
            detail.update({
                "used_fallback": False,
                "emotion": parsed["emotion"],
                "emotion_label": parsed["emotion_label"],
                "output_mode": parsed["output_mode"],
                "action_script": parsed.get("action_script"),
                "sound_cue": parsed.get("sound_cue"),
                "speech_intent": parsed.get("speech_intent"),
            })
            return parsed, detail
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err = error_kind(exc)
            detail["latency_ms"] = round((self.clock() - started) * 1000, 1)
            # If streaming timed out after already producing perception & thinking lines, salvage them!
            if parser.raw:
                try:
                    salvaged = parse_brain_plan(
                        parser.raw, allowed_actions=allowed, decision_hint=decision_hint,
                    )
                except Exception:
                    salvaged = None
                if salvaged is not None:
                    detail.update({
                        "used_fallback": False,
                        "error": f"partial:{err}",
                        "emotion": salvaged["emotion"],
                        "emotion_label": salvaged["emotion_label"],
                        "output_mode": salvaged["output_mode"],
                        "action_script": salvaged.get("action_script"),
                        "sound_cue": salvaged.get("sound_cue"),
                        "speech_intent": salvaged.get("speech_intent"),
                    })
                    return salvaged, detail
            detail["error"] = err
            self.stats[robot_id]["llm_failures"] += 1
            self.stats[robot_id]["last_error"] = f"llm:{err}"
            log.info("face_emotion llm failed robot=%s model=%s error=%s", robot_id, model, err)
            return None, detail

    async def _execute_output(self, robot_id, client, record, *, force_output=False):
        channels = record["channels"]
        robot = self.runtime.robots[robot_id]
        cycle_id = record["cycle_id"]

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
                    reply_tone=record.get("reply_tone"),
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
    @staticmethod
    def _build_face_info(scene, *, person_present=None):
        if not isinstance(scene, dict):
            return {
                "people_count": 0, "subject": None, "subject_known": False,
                "identity_confidence": None, "is_gaze_target": False,
                "position": None, "action": None, "action_detail": None,
                "holding": None, "raw_expression": None, "visual_source": "none",
                "scene_summary": "", "faces": [],
            }
        present = scene.get("person_present", False) if person_present is None else bool(person_present)
        return {
            "people_count": scene.get("people_count", 0) if present else 0,
            "subject": scene.get("subject") if present else None,
            "subject_known": bool(scene.get("subject_known")) if present else False,
            "identity_confidence": scene.get("identity_confidence") if present else None,
            "is_gaze_target": bool(scene.get("is_gaze_target")) if present else False,
            "position": scene.get("position") if present else None,
            "action": scene.get("action") if present else None,
            "action_detail": scene.get("action_detail") if present else None,
            "holding": scene.get("holding") if present else None,
            "raw_expression": scene.get("raw_expression") if present else None,
            "visual_source": scene.get("source") or "unknown",
            "scene_summary": str(scene.get("scene_summary") or "")[:300],
            "faces": list(scene.get("faces") or ()) if present else [],
        }

    def dialogue_hint(self, robot_id):
        """Compact live emotion + speaking-tone snippet for Realtime session.instructions."""
        if not self.enabled or not self.inject_into_dialogue or robot_id not in self.latest:
            return ""
        latest = self.latest.get(robot_id)
        if not latest or not latest.get("person_present"):
            return ""
        if self.clock() - self._hint_at.get(robot_id, -1e9) > DIALOGUE_HINT_TTL_SECONDS:
            return ""
        if not (latest.get("perception_text") or latest.get("reply_tone")):
            return ""
        return dialogue_emotion_hint(
            emotion_label=latest.get("emotion_label") or "",
            perception_text=latest.get("perception_text") or "",
            reply_tone=latest.get("reply_tone") or "",
        )

    def _notify_dialogue(self, robot_id):
        """Trigger non-blocking Realtime session.update when emotion/tone changes."""
        if not self.inject_into_dialogue:
            return False
        client = self.runtime.realtime.get(robot_id)
        if client is None or not client.ready:
            return False
        notify = getattr(client, "emotion_changed", None) or getattr(client, "visual_changed", None)
        if callable(notify):
            notify()
            return True
        return False

    def _note_no_person(self, robot_id, source, *, jpeg=None, frame_age_ms=None):
        self._hint_at[robot_id] = -1e9
        self._notify_dialogue(robot_id)
        cycle_id = uuid4().hex[:12]
        frame_url = self._save_frame(robot_id, cycle_id, jpeg) if jpeg else None
        record = self._empty_record(
            robot_id, cycle_id, source=source, note="当前画面里没有人。",
            has_image=bool(jpeg), frame_age_ms=frame_age_ms, frame_url=frame_url,
        )
        self._store(robot_id, record)
        self._emit_perceived(robot_id, record)

    def _empty_record(
        self, robot_id, cycle_id, *, source, note,
        has_image=False, frame_age_ms=None, frame_url=None,
        decision_detail=None, face_info=None, model_label=None, latency_ms=0.0,
    ):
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
            "intensity_label": "无",
            "confidence": None,
            "has_image": bool(has_image),
            "frame_age_ms": frame_age_ms,
            "frame_url": frame_url,
            "frame_ts_ms": ts_ms if frame_url else None,
            "face_info": face_info or self._build_face_info(None),
            "decision_detail": decision_detail,
            "llm_detail": None,
            "perception_text": note,
            "display_perception_text": note,
            "thinking_text": "画面里没有人，保持静候，不触发动作或发声。",
            "display_thinking_text": "画面里没有人，保持静候，不触发动作或发声。",
            "output_mode": "observe",
            "output_mode_label": "无人待机",
            "channels": [],
            "output_text": "无人画面，不输出。",
            "display_output_text": "无人画面，不输出。",
            "reply_tone": None,
            "display_reply_tone": None,
            "dialogue_injected": False,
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
            "model": model_label,
            "decision_model": (decision_detail or {}).get("model"),
            "llm_model": None,
            "decision_ms": (decision_detail or {}).get("latency_ms"),
            "llm_ms": None,
            "latency_ms": latency_ms,
            "stage": "idle",
        }

    def _store(self, robot_id, record):
        self.latest[robot_id] = record
        self.history[robot_id].appendleft(record)
        self._prune_frames(robot_id)

    def _find_cycle(self, robot_id, cycle_id):
        for item in self.history[robot_id]:
            if item["cycle_id"] == cycle_id:
                return item
        return None

    def _perceived_payload(self, record):
        face = record.get("face_info") or {}
        dec = record.get("decision_detail") or {}
        dec_emo = dec.get("emotion") or {}
        dec_person = dec.get("has_person") or {}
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
            "frame_url": record.get("frame_url"),
            "frame_ts_ms": record.get("frame_ts_ms"),
            "face_info": face,
            "decision_detail": record.get("decision_detail"),
            "llm_detail": record.get("llm_detail"),
            "face_position": face.get("position"),
            "face_action": face.get("action_detail") or face.get("action"),
            "raw_expression": face.get("raw_expression"),
            "decision_model": dec.get("model"),
            "decision_emotion": dec_emo.get("choice"),
            "decision_emotion_label": dec_emo.get("label"),
            "decision_confidence": dec_emo.get("confidence"),
            "has_person_confidence": dec_person.get("confidence"),
            "decision_top_emotions": dec_emo.get("top") or [],
            "model": record["model"],
            "latency_ms": record["latency_ms"],
            "ts_ms": record["ts_ms"],
        }

    def _output_payload(self, record, *, stage):
        dec = record.get("decision_detail") or {}
        dec_emo = dec.get("emotion") or {}
        dec_mode = dec.get("output_mode") or {}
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
            "reply_tone": record.get("reply_tone"),
            "display_reply_tone": record.get("display_reply_tone"),
            "dialogue_injected": bool(record.get("dialogue_injected")),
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
            "frame_url": record.get("frame_url"),
            "frame_ts_ms": record.get("frame_ts_ms"),
            "face_info": record.get("face_info"),
            "decision_detail": record.get("decision_detail"),
            "llm_detail": record.get("llm_detail"),
            "decision_emotion": dec_emo.get("choice"),
            "decision_emotion_label": dec_emo.get("label"),
            "decision_confidence": dec_emo.get("confidence"),
            "decision_output_mode": dec_mode.get("choice"),
            "source": record["source"],
            "model": record["model"],
            "latency_ms": record["latency_ms"],
            "ts_ms": self.wall_clock(),
        }

    def _emit_stream_init(self, robot_id, record):
        payload = self._perceived_payload(record)
        payload["field"] = "init"
        payload["stage"] = record.get("stage") or "streaming"
        payload["done"] = False
        self._publish(robot_id, "emotion.delta", payload)

    def _emit_delta(self, robot_id, record, *, field, delta, display_delta, text, display_text, done):
        self._publish(robot_id, "emotion.delta", {
            "cycle_id": record["cycle_id"],
            "field": field,
            "delta": delta,
            "display_delta": display_delta,
            "text": text,
            "display_text": display_text,
            "done": bool(done),
            "stage": "streaming",
            "person_present": True,
            "emotion": record["emotion"],
            "emotion_label": record["emotion_label"],
            "emoji": record["emoji"],
            "frame_url": record.get("frame_url"),
            "ts_ms": record["ts_ms"],
        })

    def _emit_perceived(self, robot_id, record):
        self._publish(robot_id, "emotion.perceived", self._perceived_payload(record))

    def _emit_output(self, robot_id, record, *, stage):
        self._publish(robot_id, "emotion.output", self._output_payload(record, stage=stage))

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
        routing = self.routing_state(robot_id)
        if not self.enabled:
            return {"enabled": False, "state": "disabled", "routing": routing}
        if not routing["is_active"] and latest is None:
            return {"enabled": True, "state": "standby", "person_present": False,
                    "emotion": None, "emotion_label": None, "emoji": None,
                    "output_mode": None, "output_mode_label": None,
                    "perception_text": None, "output_text": None, "ts_ms": None,
                    "routing": routing}
        if latest is None:
            return {"enabled": True, "state": "waiting", "person_present": False,
                    "emotion": None, "emotion_label": None, "emoji": None,
                    "output_mode": None, "output_mode_label": None,
                    "perception_text": None, "output_text": None, "ts_ms": None,
                    "routing": routing}
        return {
            "enabled": True,
            "state": "standby" if not routing["is_active"] else ("active" if latest["person_present"] else "idle"),
            "person_present": latest["person_present"],
            "emotion": latest["emotion"],
            "emotion_label": latest["emotion_label"],
            "emoji": latest["emoji"],
            "output_mode": latest["output_mode"],
            "output_mode_label": latest["output_mode_label"],
            "perception_text": latest["perception_text"],
            "output_text": latest["output_text"],
            "ts_ms": latest["ts_ms"],
            "routing": routing,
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
            "camera_routing": self.routing_state(robot_id),
            "dialogue_inject_enabled": self.inject_into_dialogue,
            "dialogue_hint_active": bool(self.dialogue_hint(robot_id)),
            "dialogue_hint_preview": self.dialogue_hint(robot_id).strip() or None,
            "models": {
                "decision_judge": judge,
                "decision_model": decision_model,
                "llm_model": getattr(self.llm, "model", None) if self.llm is not None else None,
                "vlm_fallback_enabled": self.vlm_fallback_enabled,
                "vlm_fallback_model": (getattr(self.llm, "model", None) if self._vlm_fallback_ready() else None),
            },
            "camera": frames.snapshot() if frames is not None else None,
            "latest_frame_url": (
                latest.get("frame_url") if (latest and latest.get("frame_url"))
                else (f"/api/robots/{quote(robot_id, safe='')}/face-emotion/frame/latest"
                      if frames is not None else None)
            ),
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

    def _vlm_fallback_ready(self):
        return bool(
            self.vlm_fallback_enabled
            and self.llm is not None
            and getattr(self.llm, "supports_images", False)
        )

    def _has_fresh_camera(self, robot_id):
        frames = getattr(self.runtime, "camera_frames", {}).get(robot_id)
        if frames is None:
            return False
        age = frames.frame_age_ms()
        return age is not None and age <= frames.max_age_ms

    async def _camera_frame(self, robot_id):
        frames = getattr(self.runtime, "camera_frames", {}).get(robot_id)
        if frames is None:
            return None, None, None
        try:
            frame = await frames.latest_jpeg()
        except Exception as exc:
            log.info("face_emotion camera_frame_error robot=%s error=%s", robot_id, type(exc).__name__)
            return None, None, None
        if frame is None:
            return None, None, None
        jpeg, age_ms = frame
        data_url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
        return jpeg, data_url, age_ms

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
