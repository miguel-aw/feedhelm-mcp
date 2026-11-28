"""What the schedule tools return: plain facts and localized messages, never caption text or paths."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from feedhelm_mcp.safety.models import Preview

type ScheduleStatus = Literal[
    "queued", "dry_run", "approval_required", "duplicate", "cancelled", "rescheduled", "unchanged"
]


class ScheduleResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ScheduleStatus
    message: str
    schedule_id: str | None = None
    when: str | None = None
    when_utc: str | None = None
    zone: str | None = None
    warnings: list[str] = Field(default_factory=list)
    preview: Preview | None = None
    pending_id: str | None = None

    def with_fields(self, **fields: Any) -> "ScheduleResult":
        return self.model_copy(update=fields)


class ScheduledView(BaseModel):
    """One waiting or finished post, as the person reads it. No caption text, only its length."""

    model_config = ConfigDict(extra="forbid")

    schedule_id: str
    kind: str
    when_local: str
    when_utc: str
    state: str
    caption_chars: int | None = None
    source: str
    late_minutes: int | None = None
    media_id: str | None = None
    message: str


class ScheduleListResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    runner: str
    upcoming: list[ScheduledView] = Field(default_factory=list)
    done: list[ScheduledView] = Field(default_factory=list)
    failed: list[ScheduledView] = Field(default_factory=list)
    missed: list[ScheduledView] = Field(default_factory=list)
    needs_check: list[ScheduledView] = Field(default_factory=list)
    since_you_last_asked: list[str] = Field(default_factory=list)
