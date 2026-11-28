"""Pure runner rules: late policy, tick plan, offline gap, outcome mapping and spool pruning.

Plain numbers in, plain values out: no clock, no settings object, no text. The tick shell passes
epoch seconds and a SchedulePolicy built from settings.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal

from feedhelm_mcp.graph.errors import ErrorKind
from feedhelm_mcp.scheduling.model import MAX_ATTEMPTS, ScheduledItem, ScheduleState

_SECONDS_PER_DAY: Final = 86_400
_SUCCESS_JOB_STATES: Final = frozenset({"published", "verified", "done"})


class LateDecision(StrEnum):
    WAIT = "wait"
    PUBLISH = "publish"
    MISS = "miss"


class Transition(StrEnum):
    PUBLISHED = "published"
    UNKNOWN = "unknown"
    FAILED = "failed"
    HALT_AND_FAIL = "halt_and_fail"
    REQUEUE = "requeue"
    RESUME = "resume"


@dataclass(frozen=True)
class SchedulePolicy:
    late_policy: Literal["publish_within_grace", "never_late"]
    grace_minutes: int
    on_time_seconds: int
    max_per_tick: int
    gap_seconds: int
    missed_keep_days: int


@dataclass(frozen=True)
class TickPlan:
    resume: tuple[ScheduledItem, ...]
    miss: tuple[ScheduledItem, ...]
    claim: tuple[ScheduledItem, ...]


@dataclass(frozen=True)
class Gap:
    from_ts: float
    to_ts: float


def late_decision(scheduled_at: float, now: float, policy: SchedulePolicy) -> LateDecision:
    late = now - scheduled_at
    if late < 0:
        return LateDecision.WAIT
    if policy.late_policy == "never_late":
        window = policy.on_time_seconds
    else:
        # A grace of 0 still means "on time", never "only the exact second".
        window = max(policy.grace_minutes * 60, policy.on_time_seconds)
    return LateDecision.PUBLISH if late <= window else LateDecision.MISS


def plan_tick(items: Iterable[ScheduledItem], now: float, policy: SchedulePolicy) -> TickPlan:
    ordered = sorted(items, key=lambda i: (i.scheduled_at, i.schedule_id))
    resume = tuple(i for i in ordered if i.state is ScheduleState.RUNNING)
    queued = [i for i in ordered if i.state is ScheduleState.QUEUED]
    miss = tuple(i for i in queued if late_decision(i.scheduled_at, now, policy) is LateDecision.MISS)
    publishable = [i for i in queued if late_decision(i.scheduled_at, now, policy) is LateDecision.PUBLISH]
    return TickPlan(resume=resume, miss=miss, claim=tuple(publishable[: policy.max_per_tick]))


def offline_gap(last_tick_at: float | None, now: float, gap_seconds: int) -> Gap | None:
    if last_tick_at is None or now - last_tick_at <= gap_seconds:
        return None
    return Gap(last_tick_at, now)


def late_seconds(published_at: float, scheduled_at: float, on_time_seconds: int) -> int | None:
    late = published_at - scheduled_at
    return None if late <= on_time_seconds else int(late)


def spool_prune_due(item: ScheduledItem, now: float, keep_days: int) -> bool:
    if item.spool_name is None or item.state in (ScheduleState.QUEUED, ScheduleState.RUNNING):
        return False
    if item.state is ScheduleState.MISSED:
        return item.finished_at is not None and item.finished_at < now - keep_days * _SECONDS_PER_DAY
    return True


def map_outcome(job_state: str | None, error_kind: str | None, attempts: int) -> Transition:
    """What a publish job's state means for its schedule row (decision table in the research)."""
    if job_state is None:
        return Transition.REQUEUE if attempts < MAX_ATTEMPTS else Transition.FAILED
    if job_state in _SUCCESS_JOB_STATES:
        return Transition.PUBLISHED
    if job_state == "unknown":
        return Transition.UNKNOWN
    if job_state == "failed":
        if error_kind == ErrorKind.ACCOUNT_LOCKED.value:
            return Transition.HALT_AND_FAIL
        if error_kind == ErrorKind.RATE_LIMITED.value and attempts < MAX_ATTEMPTS:
            return Transition.REQUEUE
        return Transition.FAILED
    return Transition.RESUME
