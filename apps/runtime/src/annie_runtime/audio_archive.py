"""What she heard and what she said, per robot and Chat, as WAV under var/recordings (11-20).

heard: exactly the 16 kHz PCM sent to the realtime model (after the input gate and AEC);
said: the 24 kHz PCM published to the Room for her speaker. Both files start at the same
moment and gaps are filled with silence, so they line up to a fraction of a second.
marks (12-07): one JSON line per provider or playback event with its place in heard.wav,
so a replay set needs no log. A provider offset (audio_start_ms / audio_end_ms, counted
from its session's first sample) is mapped through the samples sent, which stays exact
across the wake pre-roll, where a second of audio is written at once.
Day folders older than keep_days are deleted at start, then the oldest ones while the disk
has less than min_free_bytes left; below that nothing is recorded.
"""

import json
import logging
import shutil
import time
import wave
from collections import deque
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)
TRACKS = {"heard": 16000, "said": 24000}
PAD_SECONDS = 0.2  # a shorter hole is jitter, not silence
NEW_FILES_AFTER_SECONDS = 600  # a long quiet starts new files instead of minutes of zeros
FREE_CHECK_SECONDS = 60
MARK_TEXT_CHARS = 200


class AudioArchive:
    def __init__(self, root, robot_id, *, clock=time.monotonic, now=datetime.now,
                 min_free_bytes=0, free=None):
        self.root, self.robot_id, self.clock, self.now = Path(root), robot_id, clock, now
        self.min_free_bytes = min_free_bytes
        self.free = free or (lambda: shutil.disk_usage(self.root).free)
        self.key = self.started = self.last_write = self.marks = None
        self.files = {}
        self.written = dict.fromkeys(TRACKS, 0)
        self.anchors = deque(maxlen=512)  # (provider sample, heard.wav sample) where a run starts
        self.sent_end = self.free_checked = None
        self.failed = False

    def heard(self, pcm, identity, sample=None):
        """sample: the provider session's count of samples before this chunk."""
        self._write("heard", pcm, identity, sample)

    def said(self, pcm, identity):
        self._write("said", pcm, identity)

    def mark(self, kind, provider_ms=None, **fields):
        """A line in <base>-marks.jsonl: what happened and where in heard.wav."""
        if self.marks is None or self.failed:
            return
        try:
            at = self._heard_sample(provider_ms)
            if at is None:
                at = max(self.written["heard"],
                         round((self.clock() - self.started) * TRACKS["heard"]))
            row = {"heard_ms": at * 1000 // TRACKS["heard"], "kind": kind}
            if provider_ms is not None:
                row["exact"] = self._heard_sample(provider_ms) is not None
            row.update((name, value[:MARK_TEXT_CHARS] if isinstance(value, str) else value)
                       for name, value in fields.items() if value is not None)
            self.marks.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            self.marks.flush()
        except Exception as exc:
            self._fail(exc)

    def _heard_sample(self, provider_ms):
        """Where a provider offset sits in heard.wav; None when that audio is not in this file."""
        if type(provider_ms) is not int or provider_ms < 0 or self.sent_end is None:
            return None
        sample, end = provider_ms * TRACKS["heard"] // 1000, self.sent_end
        for first, position in reversed(self.anchors):
            if first <= sample:
                return position + sample - first if sample <= end else None
            end = first
        return None

    def _write(self, track, pcm, identity, sample=None):
        if not pcm or self.failed:
            return
        try:
            key = (identity.get("chat_id"), identity.get("session_epoch"))
            now = self.clock()
            if self.files and (key != self.key or now - self.last_write > NEW_FILES_AFTER_SECONDS):
                self.close()
            if self.free_checked is None or now - self.free_checked > FREE_CHECK_SECONDS:
                self.free_checked = now
                if self.min_free_bytes and self.free() < self.min_free_bytes:
                    raise OSError("less free disk space than [recording] min_free_gb")
            if not self.files:
                self._open(identity, key, now)
            rate = TRACKS[track]
            behind = round((now - self.started) * rate) - self.written[track]
            padded = behind > rate * PAD_SECONDS
            if padded:
                self.files[track].writeframesraw(bytes(2 * behind))
                self.written[track] += behind
            if track == "heard" and sample is not None:
                if padded or sample != self.sent_end:
                    self.anchors.append((sample, self.written[track]))
                self.sent_end = sample + len(pcm) // 2
            self.files[track].writeframesraw(pcm)
            self.written[track] += len(pcm) // 2
            self.last_write = now
        except Exception as exc:
            self._fail(exc)

    def _fail(self, exc):
        """A full disk or a bug here must never touch the conversation: stop recording."""
        self.failed = True
        logger.warning("audio_archive_failed robot=%s error=%s: %s", self.robot_id,
                       type(exc).__name__, exc)
        self.close()

    def _open(self, identity, key, now):
        stamp = self.now()
        folder = self.root / f"{stamp:%Y%m%d}" / self.robot_id
        folder.mkdir(parents=True, exist_ok=True)
        base = folder / f"{stamp:%H%M%S}-{str(identity.get('chat_id') or 'chat')[:8]}"
        for track, rate in TRACKS.items():
            out = wave.open(f"{base}-{track}.wav", "wb")
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            self.files[track] = out
        Path(f"{base}.json").write_text(json.dumps(
            {"robot_id": self.robot_id, "chat_id": identity.get("chat_id"),
             "persona_id": identity.get("persona_id"),
             "session_epoch": identity.get("session_epoch"),
             "started": stamp.isoformat(timespec="milliseconds")}, ensure_ascii=False))
        self.marks = open(f"{base}-marks.jsonl", "a", encoding="utf-8")
        self.key, self.started, self.last_write = key, now, now
        self.written = dict.fromkeys(TRACKS, 0)
        self.anchors.clear()
        self.sent_end = None
        logger.info("audio_archive_started robot=%s chat=%s files=%s", self.robot_id,
                    identity.get("chat_id"), base)

    def close(self):
        for out in (*self.files.values(), self.marks):
            try:
                if out is not None:
                    out.close()  # writes the final WAV header
            except Exception as exc:
                logger.warning("audio_archive_close_failed robot=%s error=%s", self.robot_id, exc)
        self.files = {}
        self.marks = self.key = None

    @staticmethod
    def prune(root, keep_days, *, today=None, min_free_bytes=0, free=None):
        """Delete day folders (YYYYMMDD) older than keep_days, then the oldest earlier days
        while the disk is short of min_free_bytes; nothing else."""
        root = Path(root)
        if not root.is_dir():
            return []
        today = today or datetime.now().date()
        free = free or (lambda: shutil.disk_usage(root).free)
        days = []
        for folder in root.iterdir():
            try:
                day = datetime.strptime(folder.name, "%Y%m%d").date()
            except ValueError:
                continue
            if folder.is_dir():
                days.append((day, folder))
        removed = []
        for day, folder in sorted(days):
            if (today - day).days >= keep_days or (
                    min_free_bytes and day < today and free() < min_free_bytes):
                shutil.rmtree(folder, ignore_errors=True)
                removed.append(folder.name)
        return removed
