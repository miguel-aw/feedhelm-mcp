"""One pass of the runner: lock, heartbeat, miss, resume, claim and publish, tidy the spool.

A thin shell over the pure policy (scheduling/policy.py), the queue (scheduling/store.py), the
approved-content guard (scheduling/guard_port.py) and the replay step. Publishing goes through the
very same `PublishService` the tools use, so safety rules, caps and the audit log apply unchanged.

Crash rule: the job id is written on the schedule row when the row is claimed, before the guard
runs. A row that is `running` is only ever resumed (never run again), and a new attempt is made only
when the job row proves nothing was sent. So `media_publish` is sent at most once per job.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from feedhelm_mcp.graph.errors import ErrorKind, GraphError
from feedhelm_mcp.publish.jobs import JobRecord, new_job_id
from feedhelm_mcp.runner import blocks
from feedhelm_mcp.runner.account import AccountVerdict, check_account
from feedhelm_mcp.runner.deps import TickDeps, policy_from_settings
from feedhelm_mcp.runner.replay import replay_request
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME, AuditLog
from feedhelm_mcp.safety.guard import CAP_REACHED
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.process_lock import try_lock
from feedhelm_mcp.safety.wiring import BUSY_SCHEDULED
from feedhelm_mcp.safety.write_pacer import WriteBlocked
from feedhelm_mcp.scheduling.guard_port import ScheduledGuard
from feedhelm_mcp.scheduling.model import RunnerKey, ScheduledItem, ScheduleState
from feedhelm_mcp.scheduling.policy import (
    TickPlan,
    Transition,
    late_seconds,
    map_outcome,
    offline_gap,
    plan_tick,
    spool_prune_due,
)
from feedhelm_mcp.scheduling.spool import SpoolError, delete_spool
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.publish_run import KEY_NOT_RESUMABLE, PublishService

_log = logging.getLogger(__name__)

KEY_ACCOUNT_CHANGED: Final = "sched.account_changed"
KEY_MISSED: Final = "sched.missed"
KEY_CHECK_INSTAGRAM: Final = "sched.check_instagram"
KEY_UNKNOWN_ERROR: Final = "fix.unknown"
KEY_ACCOUNT_LOCKED: Final = "fix.account_locked"
KEY_WRITE_BLOCKED_LOCK: Final = "write.blocked_account_lock"
SKIP_BUSY: Final = "busy"
SKIP_HALTED: Final = "halted"
SKIP_BLOCKED: Final = "blocked"
SKIP_GATE: Final = "gate"

# A job stores the catalog key of its failure; the policy speaks in error kinds.
_KIND_OF_KEY: Final = {"fix.account_locked": "account_locked", "fix.rate_limited": "rate_limited"}
_DONE_JOB_STATES: Final = frozenset({"published", "verified", "done"})


@dataclass
class TickReport:
    """Counts and ids only: nothing the person wrote ever reaches a log line or this report."""

    skipped: str | None = None
    published: int = 0
    missed: int = 0
    failed: int = 0
    resumed: int = 0
    requeued: int = 0
    unknown: int = 0
    claimed: int = 0


def _service(deps: TickDeps, item: ScheduledItem) -> PublishService:
    stack = deps.stack
    return PublishService(stack.runtime, ScheduledGuard(stack.guard, item), deps.settings, stack.deps)


def _now(deps: TickDeps) -> float:
    return deps.clock.now().timestamp()


def _heartbeat(deps: TickDeps, now: float) -> None:
    store = deps.store
    raw = store.runner_get(RunnerKey.LAST_TICK_AT)
    last = None if raw is None else float(raw)
    gap = offline_gap(last, now, deps.settings.runner_gap_seconds)
    if gap is not None:
        store.runner_set(RunnerKey.OFFLINE_GAP_FROM, str(gap.from_ts))
        store.runner_set(RunnerKey.OFFLINE_GAP_TO, str(gap.to_ts))
    if last is not None:
        store.runner_set(RunnerKey.PREV_TICK_AT, str(last))
    store.runner_set(RunnerKey.LAST_TICK_AT, str(now))


def _job_of(deps: TickDeps, item: ScheduledItem) -> JobRecord | None:
    if item.job_id is None:
        return None
    return deps.stack.deps.jobs.store().get(item.job_id)


@dataclass(frozen=True)
class _Problem:
    """What stopped a call: a catalog key, how long to wait, and whether the tick must stop."""

    key: str
    retry_after_seconds: float | None = None
    kind: ErrorKind | None = None
    pre_send_stop: bool = False  # nothing was sent and waiting fixes it: refund the attempt, stop the tick


def _settle(deps: TickDeps, item: ScheduledItem, report: TickReport, problem: _Problem | None) -> None:
    """Map what the job row says to the schedule row. The job row is the truth."""
    store = deps.store
    row = store.get(item.schedule_id)
    if row is None or row.state is not ScheduleState.RUNNING:
        return
    job = _job_of(deps, row)
    job_state: str | None = None if job is None else job.state
    job_key = None if job is None else job.error_kind
    if job_key == KEY_NOT_RESUMABLE:
        job_state = None  # no container ever existed: nothing was sent
    kind = _KIND_OF_KEY.get(job_key or "", job_key)
    if kind == ErrorKind.RATE_LIMITED.value:
        retry = None if problem is None else problem.retry_after_seconds
        blocks.set_block(store, blocks.BLOCK_RATE_LIMIT, _now(deps), retry)
    transition = map_outcome(job_state, kind, row.attempts)
    error_key = job_key if job is not None and job_key != KEY_NOT_RESUMABLE else (problem and problem.key)
    match transition:
        case Transition.PUBLISHED:
            late = late_seconds(_now(deps), row.scheduled_at, deps.settings.schedule_on_time_seconds)
            store.finish(
                row.schedule_id,
                ScheduleState.PUBLISHED,
                media_id=None if job is None else job.media_id,
                late_seconds=late,
            )
            report.published += 1
        case Transition.UNKNOWN:
            store.finish(row.schedule_id, ScheduleState.UNKNOWN, error_key=KEY_CHECK_INSTAGRAM)
            report.unknown += 1
        case Transition.HALT_AND_FAIL:
            _halt_and_fail(deps, row, report)
        case Transition.REQUEUE:
            store.requeue(row.schedule_id)
            report.requeued += 1
        case Transition.FAILED:
            store.finish(row.schedule_id, ScheduleState.FAILED, error_key=error_key or KEY_UNKNOWN_ERROR)
            report.failed += 1
        case Transition.RESUME:
            pass  # still processing: the next tick resumes it


def _halt_and_fail(deps: TickDeps, row: ScheduledItem, report: TickReport) -> None:
    blocks.halt(deps.store)
    deps.store.finish(row.schedule_id, ScheduleState.FAILED, error_key=KEY_ACCOUNT_LOCKED)
    report.failed += 1


def _wait_seconds(exc: SafetyProblem) -> float | None:
    minutes = exc.fields.get("minutes")
    return float(minutes) * 60.0 if isinstance(minutes, int | float) else None


def _problem_of(exc: SafetyProblem | GraphError) -> _Problem:
    if isinstance(exc, GraphError):
        minutes = exc.retry_after_minutes
        return _Problem(exc.hint_key, None if minutes is None else minutes * 60.0, exc.kind)
    if isinstance(exc, WriteBlocked):
        if exc.key == KEY_WRITE_BLOCKED_LOCK:
            return _Problem(KEY_ACCOUNT_LOCKED, kind=ErrorKind.ACCOUNT_LOCKED)
        return _Problem(exc.key, _wait_seconds(exc), ErrorKind.RATE_LIMITED, pre_send_stop=True)
    if exc.key == CAP_REACHED:
        return _Problem(exc.key, _wait_seconds(exc), pre_send_stop=True)
    return _Problem(exc.key, pre_send_stop=exc.key == BUSY_SCHEDULED)


def _stop_before_send(deps: TickDeps, item: ScheduledItem, problem: _Problem, report: TickReport) -> None:
    """A cap, a rate block or a busy write lock: nothing was sent, so the item waits for a later tick."""
    if problem.key != BUSY_SCHEDULED:
        reason = blocks.BLOCK_RATE_LIMIT if problem.kind is ErrorKind.RATE_LIMITED else blocks.BLOCK_CAP
        blocks.set_block(deps.store, reason, _now(deps), problem.retry_after_seconds)
    if deps.store.requeue(item.schedule_id, refund_attempt=True):
        report.requeued += 1


async def _guarded(
    deps: TickDeps, item: ScheduledItem, report: TickReport, call: Callable[[], Awaitable[object]]
) -> bool:
    """Run one publish call. Returns True when the tick must stop here."""
    problem: _Problem | None = None
    try:
        await call()
    except ToolProblem as exc:
        deps.store.finish(item.schedule_id, ScheduleState.FAILED, error_key=exc.key)
        report.failed += 1
        return False
    except (SafetyProblem, GraphError) as exc:
        problem = _problem_of(exc)
    if problem is not None and problem.pre_send_stop and _job_of(deps, item) is None:
        _stop_before_send(deps, item, problem, report)
        return True
    if problem is not None and problem.kind is ErrorKind.ACCOUNT_LOCKED and _job_of(deps, item) is None:
        row = deps.store.get(item.schedule_id)
        if row is not None and row.state is ScheduleState.RUNNING:
            _halt_and_fail(deps, row, report)
        return True
    _settle(deps, item, report, problem)
    return blocks.halted(deps.store) or blocks.block_active(deps.store, _now(deps))


async def _publish_new(deps: TickDeps, item: ScheduledItem, report: TickReport) -> bool:
    store = deps.store
    if not store.claim(item.schedule_id, new_job_id()):
        return False
    report.claimed += 1
    row = store.get(item.schedule_id)
    if row is None or row.job_id is None:
        return False
    request = await replay_request(row, deps.replay)
    if isinstance(request, str):
        store.finish(row.schedule_id, ScheduleState.FAILED, error_key=request)
        report.failed += 1
        return False
    service = _service(deps, row)
    job_id = row.job_id
    key = f"sched-{row.schedule_id}-{row.attempts}"

    async def call() -> object:
        return await service.run(
            request, dry_run=False, confirm_token=None, idempotency_key=key, job_id=job_id
        )

    return await _guarded(deps, row, report, call)


def _needs_meta(deps: TickDeps, item: ScheduledItem) -> bool:
    """A running row only talks to Meta when its job is still in flight."""
    job = _job_of(deps, item)
    return job is not None and job.state not in ("verified", "done", "failed")


async def _resume(deps: TickDeps, item: ScheduledItem, report: TickReport) -> bool:
    job = _job_of(deps, item)
    if job is None or job.state in ("verified", "done", "failed"):
        _settle(deps, item, report, None)
        return False
    report.resumed += 1
    service = _service(deps, item)
    job_id = job.job_id
    key = f"sched-cont-{item.schedule_id}-{item.attempts}"

    async def call() -> object:
        return await service.resume(job_id, dry_run=False, confirm_token=None, idempotency_key=key)

    return await _guarded(deps, item, report, call)


def _sweep_spool(deps: TickDeps, now: float) -> None:
    keep = deps.settings.schedule_missed_keep_days
    for item in deps.store.list_items(include_done=True):
        if item.spool_name is None or not spool_prune_due(item, now, keep):
            continue
        try:
            delete_spool(deps.state_dir, item.spool_name)
        except (SpoolError, OSError):
            _log.warning("could not remove a spool file for schedule %s", item.schedule_id)


def _spacing_ok(deps: TickDeps) -> bool:
    """True when a Meta write by any process started less than write_min_interval_seconds ago."""
    interval = deps.settings.write_min_interval_seconds
    if interval <= 0:
        return True
    stack = deps.stack
    audit = AuditLog(
        deps.state_dir / AUDIT_FILE_NAME,
        max_bytes=deps.settings.audit_max_bytes,
        keep_files=deps.settings.audit_keep_files,
        redactor=stack.safety.redactor,
        clock=stack.safety.clock,
    )
    since = deps.clock.now() - timedelta(seconds=interval)
    return not audit.event_times("started", since, remote_only=True)


def _mark_missed(deps: TickDeps, plan: TickPlan, report: TickReport, why: str | None) -> None:
    if why is None:
        why = blocks.KEY_MISSED_NO_TOKEN if blocks.token_problem(deps.store) else KEY_MISSED
    for item in plan.miss:
        if deps.store.mark_missed(item.schedule_id, why):
            report.missed += 1


def _wrong_account(deps: TickDeps, item: ScheduledItem, account_id: str | None) -> bool:
    configured = deps.settings.ig_user_id
    return item.ig_user_id != configured or (account_id is not None and item.ig_user_id != account_id)


def _fail_account_changed(deps: TickDeps, item: ScheduledItem, report: TickReport) -> None:
    if item.state is ScheduleState.QUEUED:
        deps.store.claim(item.schedule_id, new_job_id())  # a failure needs the row to be running
    if deps.store.finish(item.schedule_id, ScheduleState.FAILED, error_key=KEY_ACCOUNT_CHANGED):
        report.failed += 1


async def _account_ok(deps: TickDeps, now: float) -> tuple[bool, str | None]:
    """The once-per-tick account read. (go ahead, the account id Meta answered)."""
    store = deps.store
    check = await check_account(deps)
    match check.verdict:
        case AccountVerdict.OK:
            if blocks.token_problem(store):
                blocks.clear_block(store)
            return True, check.account_id
        case AccountVerdict.TOKEN_INVALID:
            blocks.note_token_problem(store)
        case AccountVerdict.LOCKED:
            blocks.halt(store)
        case AccountVerdict.RATE_LIMITED:
            blocks.set_block(store, blocks.BLOCK_RATE_LIMIT, now, check.retry_after_seconds)
        case AccountVerdict.UNAVAILABLE:
            _log.warning("the account could not be read this tick; trying again next tick")
    return False, None


async def _tick(deps: TickDeps) -> TickReport:
    store = deps.store
    now = _now(deps)
    _heartbeat(deps, now)
    if blocks.halted(store):
        return TickReport(skipped=SKIP_HALTED)
    report = TickReport()
    plan = plan_tick(store.list_items(), now, policy_from_settings(deps.settings))
    gate = blocks.gate_reason(deps.settings, deps.stack.token_source)
    _mark_missed(deps, plan, report, gate)
    if gate is not None:
        report.skipped = SKIP_GATE
        _sweep_spool(deps, now)
        return report
    if blocks.block_active(store, now):
        report.skipped = SKIP_BLOCKED
        _sweep_spool(deps, now)
        return report
    work = [i for i in plan.resume if _needs_meta(deps, i)]
    wrong = [i for i in (*plan.resume, *plan.claim) if _wrong_account(deps, i, None)]
    account_id: str | None = None
    if (work or plan.claim) and len(wrong) < len(work) + len(plan.claim):
        ok, account_id = await _account_ok(deps, now)
        if not ok:
            report.skipped = SKIP_HALTED if blocks.halted(store) else SKIP_BLOCKED
            _sweep_spool(deps, now)
            return report
    stop = False
    for item in plan.resume:
        if _wrong_account(deps, item, account_id):
            _fail_account_changed(deps, item, report)
        elif not stop:
            stop = await _resume(deps, item, report)
    claims = () if stop or not _spacing_ok(deps) else plan.claim
    for item in claims:
        if _wrong_account(deps, item, account_id):
            _fail_account_changed(deps, item, report)
        elif not stop:
            stop = await _publish_new(deps, item, report)
    _sweep_spool(deps, now)
    return report


async def run_tick(deps: TickDeps) -> TickReport:
    lock = try_lock(deps.tick_lock_path)
    if lock is None:
        return TickReport(skipped=SKIP_BUSY)
    try:
        return await _tick(deps)
    finally:
        lock.release()
