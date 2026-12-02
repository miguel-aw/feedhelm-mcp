"""Write caps per hour, per day and per burst window, counted from the audit log.

The server has no concept of a chat "turn", so the burst window is the honest substitute for a
per-turn cap. Counts come from `started` audit entries only: a failed or unknown attempt still
reached Meta, so it counts, while dry runs and rejections never do. Because the source is the
audit file, a restart or a new guard instance sees the same counts. Local queue changes (remote
false) are audited but never count: only writes that reach Meta use up the caps. The verdict depends only on
timestamps, never on payload text.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.safety.audit import AuditLog

type CapReason = Literal["hour", "day", "burst", "interval"]

COUNTED_EVENT: Final = "started"
HOUR_SECONDS: Final = 3600
DAY_SECONDS: Final = 86400
REASON_KEYS: Final[dict[str, str]] = {
    "hour": "write.cap_reason_hour",
    "day": "write.cap_reason_day",
    "burst": "write.cap_reason_burst",
    "interval": "write.cap_reason_interval",
}


@dataclass(frozen=True)
class CapPolicy:
    per_hour: int
    per_day: int
    burst_max: int
    burst_window_seconds: int
    min_interval_seconds: int = 0

    @classmethod
    def from_settings(cls, settings: Settings) -> "CapPolicy":
        return cls(
            per_hour=settings.write_cap_per_hour,
            per_day=settings.write_cap_per_day,
            burst_max=settings.write_burst_max,
            burst_window_seconds=settings.write_burst_window_seconds,
            min_interval_seconds=math.ceil(settings.write_min_interval_seconds),
        )


@dataclass(frozen=True)
class CapVerdict:
    allowed: bool
    reason: CapReason | None
    retry_after_seconds: int | None

    @property
    def retry_after_minutes(self) -> int:
        if self.retry_after_seconds is None:
            return 0
        return max(1, math.ceil(self.retry_after_seconds / 60))

    @property
    def reason_key(self) -> str | None:
        return None if self.reason is None else REASON_KEYS[self.reason]


def wait_for_times(times: Sequence[float], now: float, window_seconds: int, limit: int) -> int | None:
    """Seconds until one more entry fits in the rolling window, or None when it already fits.

    `times` are epoch seconds, oldest first; the single implementation of the window math, shared
    by the write caps and the comment autopilot pacing."""
    in_window = [t for t in times if t >= now - window_seconds]
    if len(in_window) < limit:
        return None
    blocking = in_window[len(in_window) - limit]  # the entry that must age out first
    return max(1, math.ceil(blocking + window_seconds - now))


def _wait_for(log: AuditLog, now: datetime, window_seconds: int, limit: int) -> int | None:
    """Seconds until one more attempt fits in the window, or None when it already fits."""
    times = log.event_times(COUNTED_EVENT, now - timedelta(seconds=window_seconds), remote_only=True)
    return wait_for_times([t.timestamp() for t in times], now.timestamp(), window_seconds, limit)


def check_caps(log: AuditLog, policy: CapPolicy, now: datetime) -> CapVerdict:
    """Ask before a write: may one more attempt start now? The longest required wait wins."""
    if now.tzinfo is None:
        raise ValueError("now must carry a timezone (UTC)")
    windows: tuple[tuple[CapReason, int, int], ...] = (
        ("hour", HOUR_SECONDS, policy.per_hour),
        ("day", DAY_SECONDS, policy.per_day),
        ("burst", policy.burst_window_seconds, policy.burst_max),
    ) + (
        # A minimum gap is a window of one: the next attempt waits until the last one is old enough.
        (("interval", policy.min_interval_seconds, 1),) if policy.min_interval_seconds > 0 else ()
    )
    worst: tuple[CapReason, int] | None = None
    for reason, window, limit in windows:
        wait = _wait_for(log, now, window, limit)
        if wait is not None and (worst is None or wait > worst[1]):
            worst = (reason, wait)
    if worst is None:
        return CapVerdict(allowed=True, reason=None, retry_after_seconds=None)
    return CapVerdict(allowed=False, reason=worst[0], retry_after_seconds=worst[1])
