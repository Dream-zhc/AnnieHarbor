"""Optional, preemptible advice for the next Realtime turn. Never requests speech."""

import asyncio
import time
from collections import deque

from annie_brain import voice_beat, voice_cue, voice_dialogue, voice_director

HINT_SECONDS = 45
PROMPTS = {"classic": voice_director, "conditional": voice_beat, "matched": voice_cue,
           "dialogue": voice_dialogue}


class VoiceDirector:
    def __init__(self, client, mode, worker=None, *, timeout=None, style="classic"):
        self.style = style
        self.prompts = PROMPTS[style]
        self.direction = self.cue = None
        self.client, self.mode, self.worker = client, mode, worker
        self.timeout = timeout
        self.scope = self.job = self.expiry = self.pending_speech = None
        self.audio = False
        self.hint = ""
        self.history = deque(maxlen=4)
        self.stats = dict(ready=0, used=0, timeout=0, failed=0, cancelled=0)

    def _scope(self):
        c = self.client
        robot_id = c.robot.config.robot_id
        life = c.inner_life
        partner = life._partner(robot_id, alone=True) if life else None
        if self.audio and not partner:
            return None  # the workbench Chat identifies typed input only
        profile = c.active_persona_profile() or {}
        return (c.robot.session_state(), c.socket, c.session, profile.get("label"),
                profile.get("dialogue_voice", ""), self.audio, partner,
                life.audience[robot_id] if life else None)

    def check_owner(self):
        if self.scope and self.scope != self._scope():
            self.invalidate()
        elif self.expiry and self.expiry.when() <= asyncio.get_running_loop().time():
            self._withdraw()
        return self.scope is not None

    def _withdraw(self):
        self.pending_speech = None
        self.direction = self.cue = None
        if self.expiry:
            self.expiry.cancel()
            self.expiry = None
        if self.hint:
            self.hint = ""
            self.client.visual_changed()

    def _cancel_job(self):
        if self.pending_speech:
            self._withdraw()
        if self.job and not self.job.done() and self.job is not asyncio.current_task():
            self.job.cancel()
            self.stats["cancelled"] += 1
        self.job = None

    def invalidate(self):
        self._cancel_job()
        self._withdraw()
        self.scope = None
        self.history.clear()

    def instructions(self):
        self.check_owner()
        return self.prompts.base_hint() + self.hint

    def sensor_prompt(self, text):
        if self.prompts not in (voice_cue, voice_dialogue):
            return self.prompts.sensor_prompt(text)
        # A predicted trigger never enters the shared Realtime instructions.
        self.check_owner()
        prompt = voice_cue.sensor_prompt(text, self.cue)
        if self.cue and prompt != voice_cue.sensor_prompt(text):
            self.stats["used"] += 1
        return prompt

    def speech_started(self):
        # Realtime may answer before final ASR. Retire any unfinished work at onset.
        self._cancel_job()
        if not self.audio:
            self.invalidate()
        elif self.check_owner() and self.hint:
            self.client.visual_changed()

    def begin(self, *, audio, source, sensor, text):
        self._cancel_job()
        if not self.worker or self.client._mind_turn or (source != "user" and not sensor):
            self.invalidate()
            return
        if source == "user":
            self.audio = audio
            scope = self._scope()
            if scope != self.scope:
                self.invalidate()
                self.scope = scope
        if not self.check_owner():
            return
        if self.direction:
            # Don't speculate before ASR or revise an answer already in flight.
            if not sensor and text and not (audio and self.client.response_id):
                turns = self._turns()
                self.hint = self.direction.hint(turns, text) if turns else ""
                if audio and self.hint:
                    self.client.visual_changed()
        if self.hint:
            self.stats["used"] += 1

    def finish(self, turn):
        self._withdraw()
        if not turn or turn["status"] != "completed" or not self.check_owner():
            self.invalidate()
            return
        if turn["turn_source"] != "user" or not turn.get("user_text"):
            return
        self.history.append(turn["turn_id"])
        if (self.prompts is voice_dialogue and turn["input_mode"] == "audio" and self.client.speech
                and turn.get("playback_evidence_status") != "speaker_reported_drained"):
            # TTS can still be playing after response.done. Only the real speaker
            # can confirm which words reached this visitor. Never hold the caller.
            self.pending_speech = turn["turn_id"]
            self.expiry = asyncio.get_running_loop().call_later(HINT_SECONDS, self._withdraw)
            return
        self.job = self.client._background(self._plan(), "voice-director")

    def speaker_drained(self, turn_id):
        if turn_id and self.pending_speech == turn_id:
            # Speech emits the event immediately before recording its evidence.
            asyncio.get_running_loop().call_soon(self._after_drain, turn_id)

    def _after_drain(self, turn_id):
        if self.pending_speech != turn_id or not self.check_owner() or not self.pending_speech:
            return
        turn = self.client.robot.turn_cache.get(turn_id)
        if turn and turn.get("playback_evidence_status") == "speaker_reported_drained":
            self._withdraw()
            self.job = self.client._background(self._plan(), "voice-director")

    def _turns(self):
        # Re-read earlier IDs so a real speaker receipt received after response.done
        # can contribute next time. Published or generated audio is never evidence.
        turns = []
        for turn_id in self.history:
            row = self.client.robot.turn_cache.get(turn_id)
            if row and row.get("user_text"):
                reply = row.get("assistant_generated_text")
                if row["input_mode"] == "audio":
                    confirmed = row.get("playback_evidence_status") == "speaker_reported_drained"
                    reply = row.get("assistant_spoken_text") if confirmed else ""
                turns.append((row["user_text"], reply or ""))
        return turns

    async def _plan(self):
        c = self.client

        def current():
            return (self.job is asyncio.current_task() and c.ready and not c._stopping
                    and not (c.speech_active or c.turn_id or c.response_id) and self.check_owner())

        if not current():
            return
        start = time.monotonic()
        try:
            turns = self._turns()
            profile = c.active_persona_profile() or {}
            async with asyncio.timeout(self.timeout) as deadline:
                raw = await self.worker.complete(
                    self.prompts.request(profile.get("dialogue_voice", ""), turns), thinking=self.mode == "deep")
            if not current():
                return  # even a provider that swallowed cancellation cannot publish
            if deadline.expired():
                raise TimeoutError
            plan = self.prompts.parse(raw, turns)
            if self.prompts is voice_dialogue:
                if not plan.useful(turns):
                    return
                self.direction, self.cue = plan, plan.signal()
            elif self.prompts is voice_cue:
                if plan.when in ("无", "气味"):
                    return
                self.cue = plan
            else:
                self.hint = plan.hint()
        except Exception as exc:
            self.stats["timeout" if isinstance(exc, TimeoutError) else "failed"] += 1
            c.publish("director.skipped", mode=self.mode, reason=type(exc).__name__)
            return
        self.expiry = asyncio.get_running_loop().call_later(HINT_SECONDS, self._withdraw)
        self.stats["ready"] += 1
        c.publish("director.ready", mode=self.mode, elapsed_ms=round(1000 * (time.monotonic() - start)))
        if self.hint:
            c.visual_changed()

    async def close(self):
        self.invalidate()
        if self.worker:
            await self.worker.close()
