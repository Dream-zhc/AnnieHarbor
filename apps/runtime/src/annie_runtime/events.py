"""Phase 8A: isolated Room facts and wake-driven event-to-Realtime delivery."""

import asyncio
import time
from collections import deque
from functools import partial

from annie_brain.event_policy import EventPolicy

GREETING_QUIET_SECONDS = 20  # no greeting within this long of the last conversation


class EventService:
    def __init__(self, runtime, *, greet_cooldown_ms=30 * 60_000, habituation=False,
                 habit_quiet_ms=120_000):
        self.runtime = runtime
        self.policies = {robot_id: EventPolicy(greet_cooldown_ms=greet_cooldown_ms,
                                               habituation=habituation,
                                               habit_quiet_ms=habit_quiet_ms)
                         for robot_id in runtime.robots}
        self.pending = {robot_id: deque(maxlen=16) for robot_id in runtime.robots}
        self.wakeups = {robot_id: asyncio.Event() for robot_id in runtime.robots}
        self.tasks = {}
        self.last_context_notice = {}

    def snapshot(self, robot_id):
        data = self.policies[robot_id].snapshot(time.time_ns() // 1_000_000)
        identity = self.runtime.session_state(robot_id)
        data["events"] = [row for row in data["events"] if all(
            row[field] == identity[field] for field in
            ("chat_id", "persona_id", "session_epoch", "generation"))]
        return {**identity, **data,
                "pending_count": sum(all(row[field] == identity[field] for field in
                    ("chat_id", "persona_id", "session_epoch", "generation"))
                    for row in self.pending[robot_id]),
                "complex_task": ("one_time_reminder_available"
                    if self.runtime.reminders.running and robot_id in self.runtime.realtime
                    else "not_configured")}

    def _publish(self, robot_id, row):
        client = self.runtime.realtime.get(robot_id)
        if client:
            if row["decision"] == "context_only":
                key = robot_id, row["kind"]
                now = time.monotonic()
                if now - self.last_context_notice.get(key, -100) < 5:
                    return
                self.last_context_notice[key] = now
            client.publish("event.policy", event_kind=row["kind"],
                           event_id=row["event_id"], decision=row["decision"],
                           status=row["status"], reason=row["reason"],
                           transport=row["transport"])

    def route(self, robot_id, event, transport):
        robot = self.runtime.robots[robot_id]
        row = self.policies[robot_id].route(
            event, robot_id=robot_id, transport=transport,
            identity=robot.session_state(), now_ms=time.time_ns() // 1_000_000,
        )
        if row["decision"] == "need_response":
            inner = getattr(self.runtime, "inner_life", None)
            if inner is not None:
                inner.on_event(robot_id, event)  # her mood first, then the reply
                if event.kind == "vision.known_arrival" and row.get("prompt"):
                    # An open thread of TA's she may ask about while greeting.
                    row["prompt"] += inner.greeting_extra(
                        robot_id, str(event.payload.get("name") or "").strip())
            if not self.runtime.started or robot_id not in self.runtime.realtime:
                row.update(status="dropped", reason="realtime_unavailable")
            elif len(self.pending[robot_id]) == self.pending[robot_id].maxlen:
                row.update(status="dropped", reason="queue_full")
            else:
                row["status"] = "waiting"
                self._enqueue(robot_id, row)
                self.wake(robot_id)
        elif row["decision"] == "habituated":
            inner = getattr(self.runtime, "inner_life", None)
            if inner is not None:
                inner.on_event(robot_id, event)
            motions = getattr(self.runtime, "motions", None)
            client = self.runtime.realtime.get(robot_id)
            if motions is not None and client is not None:
                row["motion"] = motions.react_quietly(robot_id, client, row["stimulus"])
        self._publish(robot_id, row)
        if row["kind"] == "vision.emotion":
            fe = getattr(self.runtime, "face_emotion", None)
            if fe is not None and row["status"] in {"dropped", "expired"}:
                fe.on_event_status(robot_id, row["event_id"], status=row["status"], reason=row["reason"])
        return row

    def _enqueue(self, robot_id, row):
        pending = self.pending[robot_id]
        if not row["kind"].startswith("sensor.") or not pending:
            pending.append(row)
            return
        # Sensors jump ahead of queued non-sensor events (greetings, emotion, inner thoughts)
        # while preserving arrival order among sensors.
        items = list(pending)
        insert_at = next((i for i, item in enumerate(items)
                          if not item["kind"].startswith("sensor.")), len(items))
        items.insert(insert_at, row)
        pending.clear()
        pending.extend(items)

    def wake(self, robot_id):
        if not self.runtime.started or not self.pending[robot_id]:
            return
        self.wakeups[robot_id].set()
        task = self.tasks.get(robot_id)
        if task is None or task.done():
            self.tasks[robot_id] = asyncio.create_task(
                self._drain(robot_id), name=f"event-policy:{robot_id}",
            )

    def cancel_sensor_retries(self, robot_id):
        client = self.runtime.realtime.get(robot_id)
        if client is not None and hasattr(client, "cancel_sensor_preempt"):
            client.cancel_sensor_preempt("user_cancel")
        pending = self.pending[robot_id]
        for row in tuple(pending):
            if row.get("retried") or row.get("reason") == "sensor_preempting":
                pending.remove(row)
                self.policies[robot_id].release_unsubmitted(row)
                row.update(status="dropped", reason="user_cancel")
                self._publish(robot_id, row)
        self.wakeups[robot_id].set()

    def _sensor_result(self, robot_id, row, outcome):
        policy = self.policies[robot_id]
        if outcome == "accepted":
            policy.confirm_submitted(row)
            return
        pending = self.pending[robot_id]
        if (outcome == "user_speaking" and not row.get("retried") and self.runtime.started
                and len(pending) < pending.maxlen):
            # Keep the original identity, TTL and single habituation charge.
            # Immediately preempt cloud user_speaking on retry instead of waiting passively.
            client = self.runtime.realtime.get(robot_id)
            row.pop("turn_id", None)
            row.update(status="waiting", reason=outcome, retried=True, force_preempt=True)
            row["_refused_speech_stopped"] = getattr(client, "_speech_stopped_count", 0)
            pending.appendleft(row)
            self.wake(robot_id)
        else:
            policy.release_unsubmitted(row)
            row.update(status="failed", reason=outcome)
        self._publish(robot_id, row)

    async def _drain(self, robot_id):
        pending, wakeup = self.pending[robot_id], self.wakeups[robot_id]
        robot = self.runtime.robots[robot_id]
        policy = self.policies[robot_id]
        while self.runtime.started and pending:
            row = pending[0]
            now_ms = time.time_ns() // 1_000_000
            if row["expires_at_ms"] <= now_ms:
                pending.popleft()
                policy.release_unsubmitted(row)
                row.update(status="expired", reason="ttl_expired")
                self._publish(robot_id, row)
                self._notify_emotion(robot_id, row)
                continue
            if any(row[k] != robot.session_state()[k] for k in
                   ("chat_id", "persona_id", "session_epoch", "generation")):
                pending.popleft()
                policy.release_unsubmitted(row)
                row.update(status="dropped", reason="session_changed")
                self._publish(robot_id, row)
                self._notify_emotion(robot_id, row)
                continue
            client = self.runtime.realtime.get(robot_id)
            sensor = row["kind"].startswith("sensor.")
            if now_ms < row.get("retry_after_ms", 0):
                blocked = "user_speaking"
            elif client is None or not client.ready:
                blocked = "realtime_unavailable"
            elif sensor and hasattr(client, "preempt_for_sensor"):
                speech = client.speech
                if client.sensor_preempt_active():
                    blocked = "sensor_preempting"
                else:
                    force_preempt = bool(row.pop("force_preempt", False))
                    stopped_ref = row.pop("_refused_speech_stopped", None)
                    need_force_silence = bool(
                        force_preempt
                        and (stopped_ref is None
                             or getattr(client, "_speech_stopped_count", 0) == stopped_ref)
                    )
                    busy = bool(
                        need_force_silence
                        or client.speech_active or client.turn_id or client.response_id
                        or getattr(client, "_provider_active_response_id", None)
                        or getattr(client, "_vision_hold", None) is not None
                        or getattr(client, "_look_deciding", None) is not None
                        or getattr(client, "_tool_worker", None) is not None
                        or (speech and speech.output_active())
                        or robot.coordinator.playback_state in {"playing", "unknown"}
                    )
                    if busy:
                        preempting = await client.preempt_for_sensor(
                            force_silence=need_force_silence,
                        )
                        blocked = "sensor_preempting" if preempting else None
                    else:
                        blocked = None
            else:
                speech = client.speech
                blocked = robot.coordinator.event_block_reason(
                    model_busy=bool(client.speech_active or client.turn_id or client.response_id),
                    playback_active=bool(speech and speech.output_active()),
                )
                if (blocked is None and row.get("wait_for_quiet")
                        and time.monotonic() - client._last_conversation_activity_t
                        < GREETING_QUIET_SECONDS):
                    # Do not greet a newcomer into someone else's conversation;
                    # if it keeps going past the event TTL, the greeting lapses.
                    blocked = "conversation_active"
            if blocked is None:
                pending.popleft()
                row.update(status="submitting", reason=None)
                self._publish(robot_id, row)
                try:
                    # Mark this as a sensor event, NEVER as a person's words or
                    # proof that the model spoke / the speaker played it.
                    options = {"sensor_result": partial(self._sensor_result, robot_id, row)} if sensor else {}
                    result = await client.submit_text(
                        "【外部事件，非用户发言】" + row["prompt"],
                        source="external", expected_identity=row,
                        listen_after=bool(row.get("listen_after")),
                        **options,
                    )
                    if row["status"] != "submitting":
                        continue  # refusal or cancellation during send
                    if not sensor:
                        policy.confirm_submitted(row)
                    row.update(status="submitted_unknown", turn_id=result["turn_id"])
                except Exception as exc:
                    policy.release_unsubmitted(row)
                    row.update(status="failed", reason=type(exc).__name__)
                self._publish(robot_id, row)
                self._notify_emotion(robot_id, row)
                continue
            prev = (row.get("status"), row.get("reason"))
            row.update(status="waiting", reason=blocked)
            if prev != ("waiting", blocked):
                self._publish(robot_id, row)
            wakeup.clear()
            remaining = max(0.0, (row["expires_at_ms"] - now_ms) / 1000)
            wait_s = min(remaining, 0.5) if blocked in {"playback_active", "conversation_active"} else remaining
            if blocked == "sensor_preempting":
                wait_s = min(remaining, 0.2)
            elif blocked == "user_speaking":
                wait_s = min(remaining, (row["retry_after_ms"] - now_ms) / 1000)
            try:
                await asyncio.wait_for(wakeup.wait(), wait_s)
            except asyncio.TimeoutError:
                pass

    def _notify_emotion(self, robot_id, row):
        if row.get("kind") != "vision.emotion":
            return
        fe = getattr(self.runtime, "face_emotion", None)
        if fe is not None:
            fe.on_event_status(
                robot_id, row.get("event_id"), status=row.get("status"),
                turn_id=row.get("turn_id"), reason=row.get("reason"),
            )

    async def close(self):
        for task in self.tasks.values():
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks.values(), return_exceptions=True)
        self.tasks.clear()
        for pending in self.pending.values():
            pending.clear()
