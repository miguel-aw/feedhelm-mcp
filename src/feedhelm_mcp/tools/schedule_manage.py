"""cancel_scheduled and reschedule_scheduled: change a queued post before it runs [EXPERIMENTAL].

Both are LOCAL guard writes (they only change this computer's queue). Cancelling needs no approval
token even in confirm mode, because it can only reduce what gets posted; this file is the only place
allowed to say so. Moving a post to a new time does need the token in confirm mode, bound to the post
and the new time. The store decides every race: a post the helper already claimed cannot be cancelled.
"""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from pydantic import Field

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.errors import ErrorKind, GraphError
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.i18n.when import format_when
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.models import Preview, WriteOutcome, WriteRequest
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.scheduling.model import (
    SCHEDULE_ID_PATTERN,
    CancelResult,
    RescheduleResult,
    ScheduledItem,
    ScheduleState,
)
from feedhelm_mcp.scheduling.spool import SpoolError, delete_spool
from feedhelm_mcp.tools.descriptions import describe
from feedhelm_mcp.tools.inputs import ConfirmToken, DryRun, IdemKey
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.publish import publish_tool_spec
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.schedule import PublishAt
from feedhelm_mcp.tools.schedule_models import ScheduleResult
from feedhelm_mcp.tools.schedule_run import CAPABILITY, ScheduleDeps, ScheduleService
from feedhelm_mcp.tools.shapes import SHORT_SCHEMA_MAX, Shape
from feedhelm_mcp.tools.spec import ToolSpec

CANCEL_REASON = "sched.cancelled_by_person"
RESCHEDULABLE = (ScheduleState.QUEUED, ScheduleState.MISSED)

SCHEDULE_ID_SHAPE = Shape("tool.shape.schedule_id", SCHEDULE_ID_PATTERN)
ScheduleId = Annotated[
    str,
    Field(max_length=SHORT_SCHEMA_MAX, description="Schedule id from schedule_post or list_scheduled"),
    SCHEDULE_ID_SHAPE,
]

CANCEL_DESCRIPTION = describe(
    "Cancels a scheduled post that has not started yet, so it will not be published. A post that is "
    "being published right now cannot be cancelled. Needs no approval code, because it only reduces "
    "what gets posted. Use list_scheduled to find the schedule id.",
    write=True,
    untrusted=True,
)
RESCHEDULE_DESCRIPTION = describe(
    "Moves a waiting (or missed) scheduled post to a new time; the content stays exactly as approved. "
    "The computer must be on, awake and logged in at the new time. In confirm mode it needs an "
    "approval code, because the post will go out at a different time. Use dry_run first.",
    write=True,
    untrusted=True,
)


def _unchanged(lang: Lang, key: str, item: ScheduledItem | None = None) -> ScheduleResult:
    return ScheduleResult(
        status="unchanged", message=t(key, lang), schedule_id=None if item is None else item.schedule_id
    )


def _local_when(item: ScheduledItem, lang: Lang) -> str:
    moment = datetime.fromtimestamp(item.scheduled_at, UTC)
    return format_when(moment, ZoneInfo(item.display_tz), lang)


def _other(outcome: WriteOutcome, lang: Lang) -> ScheduleResult:
    """A dry run or a request for approval: nothing changed yet."""
    return ScheduleResult(
        status="dry_run" if outcome.status == "dry_run" else "approval_required",
        message=t(outcome.message_key, lang, **outcome.message_fields),
        preview=outcome.preview,
        pending_id=outcome.pending_id,
    )


async def _spool_present(sdeps: ScheduleDeps, item: ScheduledItem) -> bool:
    if item.replay_tool != "publish_reel_file":
        return True
    name = item.spool_name
    if name is None or Path(name).name != name:
        return False
    return await asyncio.to_thread((sdeps.state_dir / "runner" / "spool" / name).is_file)


def _definite_refusal(key: str) -> GraphError:
    """A refusal inside execute: nothing changed, and the guard must record it as a definite failure."""
    return GraphError(kind=ErrorKind.INVALID_REQUEST, hint_key=key, local=True)


def schedule_manage_specs(
    rt: ReadRuntime, guard: GuardPort, settings: Settings, deps: PublishDeps, sdeps: ScheduleDeps
) -> list[ToolSpec]:
    service = ScheduleService(rt, guard, settings, deps, sdeps)
    lang = rt.lang

    async def cancel_scheduled(schedule_id: ScheduleId, dry_run: DryRun = False) -> ScheduleResult:
        store = sdeps.store()
        item = store.get(schedule_id)
        if item is None:
            return _unchanged(lang, "sched.not_found")
        if item.state is ScheduleState.RUNNING:
            return _unchanged(lang, "sched.cancel_running", item)
        if item.state is not ScheduleState.QUEUED:
            return _unchanged(lang, "sched.cancel_already_done", item)
        shown = _local_when(item, lang)

        async def preview(reader: ReadOnlyGraph) -> Preview:
            fields = {"schedule_id": schedule_id, "when": shown, "kind": item.kind, "state": item.state.value}
            return Preview(summary_key="write.dry_run", fields=fields, would_change=False)

        async def execute(writer: GraphWriter) -> str:
            verdict = store.cancel(schedule_id, CANCEL_REASON)
            if verdict is CancelResult.RUNNING:
                raise _definite_refusal("sched.cancel_running")
            if verdict is not CancelResult.CANCELLED:
                raise _definite_refusal("sched.cancel_already_done")
            if item.spool_name is not None:
                try:
                    await asyncio.to_thread(delete_spool, sdeps.state_dir, item.spool_name)
                except SpoolError:
                    pass  # the post is cancelled; a leftover copy is swept with the runner folder
            return schedule_id

        outcome = await guard.run(
            WriteRequest(
                tool="cancel_scheduled",
                capability=CAPABILITY,
                args={"schedule_id": schedule_id},
                local=True,
                needs_approval=False,
            ),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=None,
            idempotency_key=None,
        )
        if outcome.status != "done":
            return _other(outcome, lang)
        return ScheduleResult(
            status="cancelled",
            schedule_id=schedule_id,
            when=shown,
            message=t("sched.cancelled", lang, when=shown),
        )

    async def reschedule_scheduled(
        schedule_id: ScheduleId,
        publish_at: PublishAt,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> ScheduleResult:
        store = sdeps.store()
        item = store.get(schedule_id)
        if item is None:
            return _unchanged(lang, "sched.not_found")
        if item.state not in RESCHEDULABLE:
            return _unchanged(lang, "sched.reschedule_not_allowed", item)
        when = await service.prepare(publish_at)
        if not await _spool_present(sdeps, item):
            raise ToolProblem("sched.reschedule_spool_gone")
        iso = when.parsed.utc.isoformat()
        shown = format_when(when.parsed.utc, when.zone, lang)

        async def preview(reader: ReadOnlyGraph) -> Preview:
            fields: dict[str, Any] = {
                "schedule_id": schedule_id,
                "old_when": _local_when(item, lang),
                "when": shown,
                "when_utc": iso,
                "zone": when.zone.key,
                "kind": item.kind,
                "warnings": list(when.warnings),
                "approval_mode": settings.approval_mode,
            }
            return Preview(summary_key="write.dry_run", fields=fields, would_change=False)

        async def execute(writer: GraphWriter) -> str:
            verdict = store.reschedule(schedule_id, when.parsed.utc.timestamp(), when.zone.key)
            if verdict is RescheduleResult.NOT_FOUND:
                raise _definite_refusal("sched.not_found")
            if verdict is not RescheduleResult.RESCHEDULED:
                raise _definite_refusal("sched.reschedule_not_allowed")
            return schedule_id

        outcome = await guard.run(
            WriteRequest(
                tool="reschedule_scheduled",
                capability=CAPABILITY,
                args={"schedule_id": schedule_id, "publish_at_utc": iso},
                local=True,
            ),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key,
        )
        if outcome.status != "done":
            return _other(outcome, lang).with_fields(
                schedule_id=schedule_id,
                when=shown,
                when_utc=iso,
                zone=when.zone.key,
                warnings=list(when.warnings),
            )
        return ScheduleResult(
            status="rescheduled",
            schedule_id=schedule_id,
            when=shown,
            when_utc=iso,
            zone=when.zone.key,
            warnings=list(when.warnings),
            message=t("sched.rescheduled", lang, when=shown),
        )

    return [
        publish_tool_spec(
            "cancel_scheduled",
            "Cancel a scheduled post",
            CANCEL_DESCRIPTION,
            cancel_scheduled,
        ),
        publish_tool_spec(
            "reschedule_scheduled",
            "Move a scheduled post to a new time",
            RESCHEDULE_DESCRIPTION,
            reschedule_scheduled,
        ),
    ]
