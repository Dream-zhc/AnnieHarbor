"""Per-robot Realtime model auto-failover (flash <-> plus) and idle recovery probe.

Pure state machine with injectable clock; no network or UI dependency.
When a robot's primary model is rejected for quota/rate-limit or fails to connect
consecutively, this robot falls back to its sibling (quota is counted per model),
then probes back to the primary model when idle.
"""

from __future__ import annotations

import re
import time
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

DEFAULT_CONSECUTIVE_FAILURES = 3
DEFAULT_PROBE_SECONDS = 180.0
MAX_PROBE_SECONDS = 1800.0
IDLE_QUIET_BEFORE_PROBE_SECONDS = 15.0

_QUOTA_ERROR_RE = re.compile(
    r"allocated\s+quota\s+exceeded|quota\s+exceeded|allocationquota|insufficient[_\s]?quota"
    r"|limit[_\s]?requests|rate[_\s]?limit|throttl|\b1007\b|\b429\b",
    re.I,
)


def default_fallback_model(primary_model: str) -> str | None:
    """The sibling of a Qwen-Audio Realtime model: plus for flash, flash for plus."""
    for size, sibling in (("plus", "flash"), ("flash", "plus")):
        if isinstance(primary_model, str) and primary_model.endswith(f"-realtime-{size}"):
            return primary_model.removesuffix(size) + sibling
    return None


def is_quota_error(error_text: str | None) -> bool:
    """True when the provider error indicates quota exhaustion or rate limiting."""
    return bool(error_text and _QUOTA_ERROR_RE.search(error_text))


def rewrite_model_url(url: str, model: str) -> str:
    """Replace only the ``model`` query param on a standard Realtime URL."""
    parsed = urlparse(url)
    if parsed.scheme in {"ws", "wss"} and parsed.path == "/api-ws/v1/realtime":
        query = parse_qs(parsed.query)
        query["model"] = [model]
        flat = [(key, values[0]) for key, values in query.items() if values]
        return urlunparse(parsed._replace(query=urlencode(flat)))
    return url


class RealtimeModelFailover:
    """Tracks primary/fallback model state for one robot."""

    def __init__(
        self,
        primary_model: str,
        primary_url: str,
        *,
        fallback_model: str | None = None,
        consecutive_threshold: int = DEFAULT_CONSECUTIVE_FAILURES,
        probe_seconds: float = DEFAULT_PROBE_SECONDS,
        max_probe_seconds: float = MAX_PROBE_SECONDS,
        clock=time.monotonic,
        wall_clock=None,
    ):
        self.primary_model = primary_model
        self.primary_url = primary_url
        derived = default_fallback_model(primary_model) if fallback_model is None else fallback_model
        self.fallback_model = derived if derived and derived != primary_model else None
        self.consecutive_threshold = max(1, int(consecutive_threshold))
        self.base_probe_seconds = max(1.0, float(probe_seconds))
        self.max_probe_seconds = max(self.base_probe_seconds, float(max_probe_seconds))
        self.clock = clock
        self.wall_clock = wall_clock or (lambda: time.time_ns() // 1_000_000)

        self.active_model = primary_model
        self.active_url = primary_url
        self.degraded = False
        self.probing = False
        self.reason: str | None = None
        self.consecutive_failures = 0
        self.downgraded_at: float | None = None
        self.downgraded_at_ms: int | None = None
        self.last_probe_at: float | None = None
        self.current_probe_interval = self.base_probe_seconds
        self.downgrade_count = 0
        self.recovery_count = 0
        self.probe_failures = 0

    @property
    def enabled(self) -> bool:
        return self.fallback_model is not None

    def _switch_to(self, model: str) -> None:
        self.active_model = model
        self.active_url = (
            self.primary_url if model == self.primary_model
            else rewrite_model_url(self.primary_url, model)
        )

    def on_connected(self) -> str | None:
        """Record a successful session handshake. Returns 'recovered' if back on primary."""
        self.consecutive_failures = 0
        if self.active_model == self.primary_model and (self.degraded or self.probing):
            self.degraded = False
            self.probing = False
            self.reason = None
            self.downgraded_at = None
            self.downgraded_at_ms = None
            self.last_probe_at = None
            self.current_probe_interval = self.base_probe_seconds
            self.recovery_count += 1
            return "recovered"
        self.probing = False
        return None

    def on_error(self, error_text: str | None) -> str | None:
        """Record a non-idle disconnect/handshake error.

        Returns:
            ``'degraded'`` when switching from primary to fallback,
            ``'probe_failed'`` when a recovery probe failed and returns to fallback,
            or ``None`` when staying on the current model.
        """
        if not self.enabled:
            return None
        now = self.clock()
        quota = is_quota_error(error_text)
        if self.probing and self.active_model == self.primary_model:
            self.probing = False
            self.degraded = True
            self.probe_failures += 1
            self.last_probe_at = now
            self.current_probe_interval = min(
                self.max_probe_seconds, self.current_probe_interval * 2.0,
            )
            self.reason = "quota_exceeded" if quota else "probe_connect_failed"
            self._switch_to(self.fallback_model)
            return "probe_failed"
        if self.active_model != self.primary_model:
            # Already on fallback: stay on fallback, do not flap back on errors.
            self.consecutive_failures += 1
            return None
        self.consecutive_failures += 1
        if quota or self.consecutive_failures >= self.consecutive_threshold:
            self.degraded = True
            self.probing = False
            self.reason = "quota_exceeded" if quota else "consecutive_connect_failures"
            self.downgraded_at = now
            self.downgraded_at_ms = self.wall_clock()
            self.last_probe_at = now
            self.current_probe_interval = self.base_probe_seconds
            self.consecutive_failures = 0
            self.downgrade_count += 1
            self._switch_to(self.fallback_model)
            return "degraded"
        return None

    def probe_due(self, *, idle_quiet_seconds: float) -> bool:
        """True when degraded long enough and idle long enough to retry primary."""
        if not (self.enabled and self.degraded and not self.probing):
            return False
        if idle_quiet_seconds < IDLE_QUIET_BEFORE_PROBE_SECONDS:
            return False
        anchor = self.last_probe_at if self.last_probe_at is not None else self.downgraded_at
        if anchor is None:
            return False
        return self.clock() - anchor >= self.current_probe_interval

    def begin_probe(self) -> bool:
        """Switch active target to primary for a single idle recovery attempt."""
        if not (self.enabled and self.degraded):
            return False
        self.probing = True
        self.last_probe_at = self.clock()
        self._switch_to(self.primary_model)
        return True

    def snapshot(self) -> dict:
        next_probe_in_s = None
        if self.enabled and self.degraded and not self.probing:
            anchor = self.last_probe_at if self.last_probe_at is not None else self.downgraded_at
            if anchor is not None:
                next_probe_in_s = max(0, round(self.current_probe_interval - (self.clock() - anchor)))
        return {
            "enabled": self.enabled,
            "primary_model": self.primary_model,
            "fallback_model": self.fallback_model,
            "active_model": self.active_model,
            "degraded": self.degraded,
            "probing": self.probing,
            "reason": self.reason,
            "consecutive_failures": self.consecutive_failures,
            "downgraded_at_ms": self.downgraded_at_ms,
            "next_probe_in_s": next_probe_in_s,
            "downgrade_count": self.downgrade_count,
            "recovery_count": self.recovery_count,
            "probe_failures": self.probe_failures,
        }
