"""Persisted stop signals of the runner: the shared halt, a timed block, and the capability gate.

All of it lives in `runner_state`, so a block set by one tick holds for the next process. Only the
person lifts a halt (`feedhelm runner resume`); a timed block ends by itself.
"""

from typing import Final

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.pacing import DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS
from feedhelm_mcp.scheduling import meta_halt
from feedhelm_mcp.scheduling.model import RunnerKey
from feedhelm_mcp.scheduling.store import ScheduleStore

HALT_ACCOUNT_LOCKED: Final = "account_locked"
BLOCK_RATE_LIMIT: Final = "rate_limit"
BLOCK_CAP: Final = "cap"
BLOCK_TOKEN: Final = "token"  # noqa: S105 - a reason label, not a secret
CAPABILITY: Final = "publish"

KEY_MISSED_PUBLISH_OFF: Final = "sched.missed_publish_off"
KEY_MISSED_NO_TOKEN: Final = "sched.missed_no_token"  # noqa: S105 - a message key, not a secret


def gate_reason(settings: Settings, token_source: str | None) -> str | None:
    """The `missed` key that explains why nothing can be published right now, or None when it can."""
    if CAPABILITY not in settings.write_capabilities:
        return KEY_MISSED_PUBLISH_OFF
    if token_source is None or not settings.ig_user_id:
        return KEY_MISSED_NO_TOKEN
    return None


def halted(store: ScheduleStore) -> bool:
    return store.runner_get(RunnerKey.HALTED_REASON) is not None


def halt(
    store: ScheduleStore,
    reason: str = HALT_ACCOUNT_LOCKED,
    hours: int = meta_halt.DEFAULT_COOLDOWN_HOURS,
) -> None:
    """The one shared halt (also written by the write guard): every writer stops until the person resumes."""
    meta_halt.trip(store, reason, store.now(), hours)


def block_active(store: ScheduleStore, now: float) -> bool:
    """True while a timed block runs. An expired time block is cleared here."""
    raw = store.runner_get(RunnerKey.BLOCKED_UNTIL)
    if raw is None:
        return False
    if now < float(raw):
        return True
    clear_block(store)
    return False


def set_block(store: ScheduleStore, reason: str, now: float, seconds: float | None) -> None:
    wait = DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS if seconds is None else seconds
    store.runner_set(RunnerKey.BLOCKED_UNTIL, str(now + wait))
    store.runner_set(RunnerKey.BLOCKED_REASON, reason)


def note_token_problem(store: ScheduleStore) -> None:
    """The token is rejected: remember why (no timer; the next tick looks again)."""
    store.runner_set(RunnerKey.BLOCKED_REASON, BLOCK_TOKEN)


def token_problem(store: ScheduleStore) -> bool:
    return store.runner_get(RunnerKey.BLOCKED_REASON) == BLOCK_TOKEN


def clear_block(store: ScheduleStore) -> None:
    store.runner_delete(RunnerKey.BLOCKED_UNTIL)
    store.runner_delete(RunnerKey.BLOCKED_REASON)
