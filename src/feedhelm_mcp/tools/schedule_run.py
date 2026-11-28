"""Queue a post for later: the one pipeline behind schedule_post and schedule_reel.

Order: the helper must exist and a token must be saved, the time is read in the person's zone, the
media is checked like an immediate publish, then the guard runs it as a LOCAL write (it only changes
this computer's queue, so Meta's caps and pacing do not apply). Approval happens here: in auto mode
the person's request is the approval, in confirm mode a token bound to the content and the planned
time. The stored row is exactly what the runner replays later.
"""

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from feedhelm_mcp.config.capabilities import WriteCapability
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.errors import HINT_TOKEN_MISSING, ErrorKind, GraphError
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.i18n.when import format_when
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.models import Preview, WriteOutcome, WriteRequest
from feedhelm_mcp.safety.payload import canonical_hash, derived_key
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.scheduling.media_url import link_may_expire
from feedhelm_mcp.scheduling.model import NewSchedule, ReplayTool
from feedhelm_mcp.scheduling.spool import SpoolError, copy_into_spool, delete_spool
from feedhelm_mcp.scheduling.status import RunnerStatus, runner_health
from feedhelm_mcp.scheduling.store import ScheduleStore
from feedhelm_mcp.scheduling.timeparse import ParsedWhen, parse_when
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.publish_run import PublishRequest, PublishService
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.schedule_models import ScheduleResult

CAPABILITY: WriteCapability = "publish"
REFUSE_HEALTH = frozenset({"sched.runner_not_available_here", "sched.runner_not_installed"})
WARN_HEALTH = frozenset({"sched.runner_not_loaded", "sched.runner_halted"})
BYTES_PER_MB = 1024 * 1024


@dataclass(frozen=True)
class ScheduleDeps:
    """What queuing needs from this computer, as callables so tests inject fakes."""

    store: Callable[[], ScheduleStore]
    runner_status: Callable[[], RunnerStatus]
    taint_probe: Callable[[], bool]
    clock: WallClock
    state_dir: Path


@dataclass(frozen=True)
class SpoolSource:
    """A local video to copy into the private spool once the post is approved."""

    path: Path = field(repr=False)
    sha256: str
    ext: str


@dataclass(frozen=True)
class QueuePlan:
    tool: str
    replay_tool: ReplayTool
    request: PublishRequest
    spool: SpoolSource | None = None


@dataclass(frozen=True)
class When:
    parsed: ParsedWhen
    zone: ZoneInfo
    warnings: tuple[str, ...]


@dataclass
class _Captured:
    duplicate: bool = False


class ScheduleService:
    def __init__(
        self, rt: ReadRuntime, guard: GuardPort, settings: Settings, deps: PublishDeps, sdeps: ScheduleDeps
    ) -> None:
        self._rt = rt
        self._guard = guard
        self._settings = settings
        self._sdeps = sdeps
        self._publish = PublishService(rt, guard, settings, deps)

    # -- before anything is read or hashed ---------------------------------------------------

    async def prepare(self, publish_at: str) -> When:
        """Helper present, token saved, time understood. Raises a plain problem otherwise."""
        now = self._sdeps.clock.now()
        status = await asyncio.to_thread(self._sdeps.runner_status)
        health = runner_health(status, now.timestamp(), self._settings.runner_gap_seconds)
        if health in REFUSE_HEALTH:
            raise ToolProblem(health)
        if not self._rt.token_configured:
            raise GraphError(kind=ErrorKind.TOKEN_MISSING, hint_key=HINT_TOKEN_MISSING, local=True)
        self._rt.require_ig_user_id()
        warnings = [t(health, self._rt.lang)] if health in WARN_HEALTH else []
        zone_name = self._settings.timezone
        parsed = parse_when(
            publish_at,
            zone=ZoneInfo(zone_name) if zone_name else None,
            now=now,
            min_lead_s=self._settings.schedule_min_lead_seconds,
            max_days=self._settings.schedule_max_days_ahead,
        )
        if isinstance(parsed, str):
            raise ToolProblem(parsed)
        if parsed.ambiguous:
            warnings.append(t("sched.time_ambiguous_note", self._rt.lang))
        return When(parsed, ZoneInfo(zone_name or "UTC"), tuple(warnings))

    # -- the queue -----------------------------------------------------------------------------

    def _grace_note(self) -> str:
        lang = self._rt.lang
        if self._settings.schedule_late_policy == "never_late":
            return t("sched.grace_note_never", lang)
        return t("sched.grace_note", lang, minutes=self._settings.schedule_grace_minutes)

    def _notes(self, plan: QueuePlan, when: When) -> list[str]:
        notes = list(when.warnings)
        if any(link_may_expire(url) for url in plan.request.urls):
            notes.append(t("sched.url_may_expire", self._rt.lang))
        return notes

    def _preview(self, plan: QueuePlan, shown: str, iso: str, zone: str, notes: list[str]) -> Any:
        request = plan.request

        async def preview(reader: ReadOnlyGraph) -> Preview:
            fields = {
                **request.preview_fields,
                "kind": request.kind,
                "when": shown,
                "when_utc": iso,
                "zone": zone,
                "caption_chars": len(request.caption),
                "warnings": notes,
                "grace_note": self._grace_note(),
                "approval_mode": self._settings.approval_mode,
            }
            return Preview(summary_key="write.dry_run", fields=fields, would_change=False)

        return preview

    async def _copy(self, source: SpoolSource, schedule_id: str) -> str:
        limit = self._settings.schedule_spool_max_mb * BYTES_PER_MB
        try:
            copied = await asyncio.to_thread(
                copy_into_spool,
                self._sdeps.state_dir,
                source.path,
                schedule_id,
                source.ext,
                source.sha256,
                limit,
            )
        except SpoolError as exc:  # a definite refusal: nothing was queued, and the guard must say so
            raise GraphError(kind=ErrorKind.INVALID_REQUEST, hint_key=exc.key, local=True) from exc
        return copied.name

    def _execute(self, plan: QueuePlan, when: When, key: str, taint: bool, captured: _Captured) -> Any:
        request = plan.request

        async def execute(writer: GraphWriter) -> str:
            schedule_id = uuid.uuid4().hex if plan.spool is not None else None
            spool_name = None
            if plan.spool is not None and schedule_id is not None:
                spool_name = await self._copy(plan.spool, schedule_id)
            inserted = self._sdeps.store().insert(
                NewSchedule(
                    replay_tool=plan.replay_tool,
                    kind=request.kind,
                    args=dict(request.args),
                    payload_hash=canonical_hash(plan.replay_tool, dict(request.args)),
                    request_key=key,
                    scheduled_at=when.parsed.utc.timestamp(),
                    display_tz=when.zone.key,
                    ig_user_id=self._rt.require_ig_user_id(),
                    after_untrusted_read=taint,
                    spool_name=spool_name,
                    schedule_id=schedule_id,
                )
            )
            if inserted.duplicate:
                captured.duplicate = True
                if spool_name is not None:
                    await asyncio.to_thread(delete_spool, self._sdeps.state_dir, spool_name)
            return inserted.item.schedule_id

        return execute

    async def queue(
        self,
        plan: QueuePlan,
        when: When,
        *,
        dry_run: bool,
        confirm_token: str | None,
        idempotency_key: str | None,
    ) -> ScheduleResult:
        await self._publish.validate(plan.request)
        lang = self._rt.lang
        notes = self._notes(plan, when)
        iso = when.parsed.utc.isoformat()
        shown = format_when(when.parsed.utc, when.zone, lang)
        guard_args = {**plan.request.args, "publish_at_utc": iso}
        key = idempotency_key or derived_key(plan.tool, guard_args)
        captured = _Captured()
        outcome = await self._guard.run(
            WriteRequest(tool=plan.tool, capability=CAPABILITY, args=guard_args, local=True),
            preview=self._preview(plan, shown, iso, when.zone.key, notes),
            execute=self._execute(plan, when, key, self._sdeps.taint_probe(), captured),
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=key,
        )
        base = ScheduleResult(
            status="queued", message="", when=shown, when_utc=iso, zone=when.zone.key, warnings=notes
        )
        return self._result(base, outcome, captured)

    def _result(self, base: ScheduleResult, outcome: WriteOutcome, captured: _Captured) -> ScheduleResult:
        lang = self._rt.lang
        if outcome.status == "done" and not captured.duplicate:
            return base.with_fields(
                status="queued",
                schedule_id=outcome.result_id,
                message=t("sched.queued", lang, when=base.when),
            )
        if outcome.status in ("done", "duplicate"):
            return self._duplicate(base, outcome.result_id)
        return base.with_fields(
            status=outcome.status,
            message=t(outcome.message_key, lang, **outcome.message_fields),
            preview=outcome.preview,
            pending_id=outcome.pending_id,
        )

    def _duplicate(self, base: ScheduleResult, schedule_id: str | None) -> ScheduleResult:
        """The same request again: point at the item already queued, shown at its own time."""
        lang = self._rt.lang
        message = t("write.duplicate", lang)
        item = None if schedule_id is None else self._sdeps.store().get(schedule_id)
        if item is None:
            return base.with_fields(status="duplicate", schedule_id=schedule_id, message=message)
        zone = ZoneInfo(item.display_tz)
        moment = datetime.fromtimestamp(item.scheduled_at, UTC)
        return base.with_fields(
            status="duplicate",
            schedule_id=item.schedule_id,
            message=message,
            when=format_when(moment, zone, lang),
            when_utc=moment.isoformat(),
            zone=zone.key,
        )
