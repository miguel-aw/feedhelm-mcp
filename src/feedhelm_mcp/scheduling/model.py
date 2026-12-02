"""Value types of the schedule queue: states, rows, new-row input and runner-state keys."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final, Literal

from feedhelm_mcp.publish.flow import JobKind

type ReplayTool = Literal["publish_image", "publish_carousel", "publish_reel", "publish_reel_file"]

SCHEDULE_ID_PATTERN: Final = r"^[0-9a-f]{32}$"

RUNNER_DIR: Final = "runner"
"""Folder under the state directory that holds the runner log, tick lock and media spool."""
RUNNER_LOG_NAME: Final = "runner.log"
TICK_LOCK_NAME: Final = "tick.lock"

MAX_ATTEMPTS: Final = 3
"""Attempts after which a "nothing was sent" retry stops and the item is marked failed."""


class ScheduleState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PUBLISHED = "published"
    FAILED = "failed"
    MISSED = "missed"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


TERMINAL: Final = frozenset(
    {
        ScheduleState.PUBLISHED,
        ScheduleState.FAILED,
        ScheduleState.MISSED,
        ScheduleState.CANCELLED,
        ScheduleState.UNKNOWN,
    }
)


class CancelResult(StrEnum):
    CANCELLED = "cancelled"
    RUNNING = "running"
    NOT_FOUND = "not_found"
    ALREADY_DONE = "already_done"


class RescheduleResult(StrEnum):
    RESCHEDULED = "rescheduled"
    NOT_ALLOWED = "not_allowed"
    NOT_FOUND = "not_found"


class RunnerKey(StrEnum):
    LAST_TICK_AT = "last_tick_at"
    PREV_TICK_AT = "prev_tick_at"
    HALTED_REASON = "halted_reason"
    HALT_UNTIL = "halt_until"
    AUTH_FAILURES = "auth_failures"
    BLOCKED_UNTIL = "blocked_until"
    BLOCKED_REASON = "blocked_reason"
    OFFLINE_GAP_FROM = "offline_gap_from"
    OFFLINE_GAP_TO = "offline_gap_to"


@dataclass(frozen=True)
class NewSchedule:
    replay_tool: ReplayTool
    kind: JobKind
    args: dict[str, Any]
    payload_hash: str
    request_key: str
    scheduled_at: float
    display_tz: str
    ig_user_id: str
    after_untrusted_read: bool = False
    spool_name: str | None = None
    # Chosen by the caller only when a file (the spool copy) must be named after the row before it exists.
    schedule_id: str | None = None


@dataclass(frozen=True)
class ScheduledItem:
    schedule_id: str
    replay_tool: ReplayTool
    kind: JobKind
    args: dict[str, Any]
    payload_hash: str
    request_key: str
    scheduled_at: float
    display_tz: str
    state: ScheduleState
    ig_user_id: str
    after_untrusted_read: bool
    spool_name: str | None
    job_id: str | None
    attempts: int
    media_id: str | None
    error_key: str | None
    late_seconds: int | None
    created_at: float
    updated_at: float
    claimed_at: float | None
    finished_at: float | None
    reported_at: float | None


@dataclass(frozen=True)
class InsertResult:
    item: ScheduledItem
    duplicate: bool
