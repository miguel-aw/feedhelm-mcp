"""The shared halt: one persisted stop for every writer (tools, runner, comment autopilot).

It lives in `runner_state` next to the halt the runner already had for an account lock, so a single
flag stops all of them and survives a restart. Only the person lifts it (`feedhelm resume`); the
cooling-off time is a floor for that, not a timer that restarts anything by itself. Thin functions
over the store: no I/O of their own, message keys only.
"""

import math
from dataclasses import dataclass
from typing import Final

from feedhelm_mcp.graph.block_signal import (
    AUTH_FAILURES_TO_HALT,
    REASON_REPEATED_AUTH,
    recent_failures,
)
from feedhelm_mcp.scheduling.model import RunnerKey
from feedhelm_mcp.scheduling.store import ScheduleStore

DEFAULT_COOLDOWN_HOURS: Final = 24
MAX_COOLDOWN_HOURS: Final = 168
HOUR_SECONDS: Final = 3600


@dataclass(frozen=True)
class HaltInfo:
    reason: str
    until: float | None  # None: no cooling-off was recorded (an older halt)

    def hours_left(self, now: float) -> int:
        """Whole hours still to wait (rounded up); 0 when the cooling-off is over."""
        if self.until is None or now >= self.until:
            return 0
        return max(1, math.ceil((self.until - now) / HOUR_SECONDS))

    def cooling(self, now: float) -> bool:
        return self.hours_left(now) > 0


def trip(store: ScheduleStore, reason: str, now: float, hours: int = DEFAULT_COOLDOWN_HOURS) -> None:
    """Stop every writer. A halt already in place keeps its reason and only ever gets longer."""
    hours = min(max(1, hours), MAX_COOLDOWN_HOURS)
    until = now + hours * HOUR_SECONDS
    current = active(store)
    if current is not None and current.until is not None and current.until > until:
        return
    store.runner_set(RunnerKey.HALTED_REASON, current.reason if current else reason)
    store.runner_set(RunnerKey.HALT_UNTIL, str(until))


def active(store: ScheduleStore) -> HaltInfo | None:
    reason = store.runner_get(RunnerKey.HALTED_REASON)
    if reason is None:
        return None
    raw = store.runner_get(RunnerKey.HALT_UNTIL)
    return HaltInfo(reason, None if raw is None else float(raw))


def clear(store: ScheduleStore) -> None:
    store.runner_delete(RunnerKey.HALTED_REASON)
    store.runner_delete(RunnerKey.HALT_UNTIL)
    store.runner_delete(RunnerKey.AUTH_FAILURES)


def note_token_rejection(store: ScheduleStore, now: float, hours: int) -> bool:
    """Count a token rejection; True (and a halt) when there were too many in a short time."""
    raw = store.runner_get(RunnerKey.AUTH_FAILURES) or ""
    stamps = [*recent_failures([float(p) for p in raw.split(",") if p], now), now]
    store.runner_set(RunnerKey.AUTH_FAILURES, ",".join(f"{s:.0f}" for s in stamps))
    if len(stamps) < AUTH_FAILURES_TO_HALT:
        return False
    trip(store, REASON_REPEATED_AUTH, now, hours)
    return True
