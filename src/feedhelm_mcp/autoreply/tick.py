"""One pass of the comment autopilot, run after the scheduled-post tick.

Order: gates, resolve rows left `sending`, poll if due, triage (and expire old rows), pick at most one,
send it. Everything is counts and codes: no comment text or reply text reaches the report, a log line
or an exception. The pass never raises (the tick must exit 0) and holds its own lock so two helper
processes never poll twice. A stop is persisted (halt, timed block, token note) and ends the pass.
"""

import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Final

from feedhelm_mcp.autoreply import sensitive
from feedhelm_mcp.autoreply.deps import AutoreplyDeps
from feedhelm_mcp.autoreply.gate import GateReason, autoreply_gate
from feedhelm_mcp.autoreply.limits import WEEK, effective_policy
from feedhelm_mcp.autoreply.model import (
    AiReport,
    AutoreplyPolicy,
    InboxRow,
    InboxState,
    WaitReason,
    needs_human_reason,
)
from feedhelm_mcp.autoreply.observe import TOOL_GATE, TOOL_WAIT, observe
from feedhelm_mcp.autoreply.paths import pass_lock_path
from feedhelm_mcp.autoreply.policy import Wait, pick_next
from feedhelm_mcp.autoreply.poll import poll_due, run_poll
from feedhelm_mcp.autoreply.rules_file import RulesFileResult
from feedhelm_mcp.autoreply.screens import normalize
from feedhelm_mcp.autoreply.send import SendOutcome, resolve_sending, send_one
from feedhelm_mcp.autoreply.triage import triage
from feedhelm_mcp.runner import blocks
from feedhelm_mcp.runner.account import AccountVerdict
from feedhelm_mcp.safety.process_lock import try_lock

_log = logging.getLogger(__name__)

KEY_LAST_GATE: Final = "last_gate"
KEY_LAST_WAIT: Final = "last_wait"
WAIT_SPACING: Final = "spacing"


@dataclass
class PassReport:
    """Counts and codes only."""

    busy: bool = False
    error: bool = False
    gate: GateReason | None = None
    account_stopped: bool = False
    polled: bool = False
    poll_stopped: str | None = None
    ingested: int = 0
    matched: int = 0
    expired: int = 0
    rules_invalid: bool = False
    resolved: int = 0
    unknown: int = 0
    wait: str | None = None
    send: SendOutcome | None = None
    ai: AiReport | None = None


def _gate(deps: AutoreplyDeps) -> GateReason | None:
    return autoreply_gate(
        capabilities=deps.settings.write_capabilities,
        token_source=deps.token_source,
        ig_user_id=deps.ig_user_id,
        store=deps.store,
        state_dir=deps.state_dir,
        halted=blocks.halted(deps.sched),
        blocked=blocks.block_active(deps.sched, deps.clock()),
    )


def _note_gate(deps: AutoreplyDeps, reason: GateReason | None) -> None:
    """One observed line each time the gate reason changes, not one per tick."""
    last = deps.store.kv_get(KEY_LAST_GATE)
    if reason is None:
        if last is not None:
            deps.store.kv_delete(KEY_LAST_GATE)
        return
    if last != reason.value:
        deps.store.kv_set(KEY_LAST_GATE, reason.value)
        observe(deps.audit, TOOL_GATE, {"reason": reason.value})


def _note_wait(deps: AutoreplyDeps, reason: str | None) -> None:
    last = deps.store.kv_get(KEY_LAST_WAIT)
    if reason is None or reason == WaitReason.NOTHING_DUE.value:
        if last is not None:
            deps.store.kv_delete(KEY_LAST_WAIT)
        return
    if last != reason:
        deps.store.kv_set(KEY_LAST_WAIT, reason)
        observe(deps.audit, TOOL_WAIT, {"reason": reason})


class _Account:
    """The account read, made at most once per pass and only when something needs the own username."""

    def __init__(self, deps: AutoreplyDeps) -> None:
        self._deps = deps
        self._done = False
        self._result: AutoreplyDeps | None = None

    async def deps(self) -> AutoreplyDeps | None:
        if self._done:
            return self._result
        self._done = True
        deps = self._deps
        if deps.account_check is None:
            self._result = deps
            return deps
        check = await deps.account_check()
        now = deps.clock()
        match check.verdict:
            case AccountVerdict.OK:
                if blocks.token_problem(deps.sched):
                    blocks.clear_block(deps.sched)
                self._result = replace(deps, own_username=check.username)
            case AccountVerdict.TOKEN_INVALID:
                blocks.note_token_problem(deps.sched)
            case AccountVerdict.LOCKED:
                blocks.halt(deps.sched)
            case AccountVerdict.RATE_LIMITED:
                blocks.set_block(deps.sched, blocks.BLOCK_RATE_LIMIT, now, check.retry_after_seconds)
            case AccountVerdict.UNAVAILABLE:
                _log.warning("autoreply: the account could not be read; trying again next pass")
        return self._result


def _spacing_ok(deps: AutoreplyDeps, now: float) -> bool:
    """False when a Meta write by any process started less than write_min_interval_seconds ago."""
    interval = deps.settings.write_min_interval_seconds
    if interval <= 0:
        return True
    since = datetime.fromtimestamp(now - interval, UTC)
    return not deps.audit.event_times("started", since, remote_only=True)


def _rules(deps: AutoreplyDeps) -> RulesFileResult:
    if deps.rules_loader is None:
        return RulesFileResult("missing", None, ())
    return deps.rules_loader()


async def _pass(deps: AutoreplyDeps) -> PassReport:
    report = PassReport()
    gate = _gate(deps)
    _note_gate(deps, gate)
    if gate is not None:
        report.gate = gate
        return report
    account = _Account(deps)
    if deps.store.rows_in_states([InboxState.SENDING], limit=1):
        working = await account.deps()
        if working is None:
            report.account_stopped = True
            return report
        settled = await resolve_sending(working)
        report.resolved, report.unknown = settled.replied, settled.unknown
    if poll_due(deps.store, deps.clock(), deps.settings):
        working = await account.deps()
        if working is None:
            report.account_stopped = True
            return report
        polled = await run_poll(working)
        report.polled = True
        report.ingested = polled.ingested
        if polled.stopped is not None:
            report.poll_stopped = polled.stopped
            return report
    done = triage(deps, _rules(deps))
    report.matched, report.expired, report.rules_invalid = done.matched, done.expired, done.rules_invalid
    gate = _gate(deps)  # the person may have paused while the poll ran
    _note_gate(deps, gate)
    if gate is not None:
        report.gate = gate
        return report
    report = await _send(deps, account, report)
    return await _ai(deps, account, report)


async def _ai(deps: AutoreplyDeps, account: _Account, report: PassReport) -> PassReport:
    """Tier 3, strictly after the rules: a rule reply sent in this pass wins the interval."""
    if deps.ai_hook is None:
        return report
    report.ai = await deps.ai_hook(deps, account.deps, may_send=report.send is None)
    return report


def _recheck_sensitive(deps: AutoreplyDeps, row: InboxRow) -> bool:
    """A last look at a matched row before it can go out: a sensitive comment goes back to the person."""
    if row.text is None:
        return False
    human = sensitive.check(normalize(row.text))
    if human is None:
        return False
    deps.store.mark_needs_human(row.comment_id, needs_human_reason(human))
    return True


async def _send(deps: AutoreplyDeps, account: _Account, report: PassReport) -> PassReport:
    now = deps.clock()
    loaded = _rules(deps)
    policy = effective_policy(
        AutoreplyPolicy.from_settings(deps.settings), None if loaded.rules is None else loaded.rules.limits
    )
    matched = [
        r
        for r in deps.store.rows_in_states([InboxState.MATCHED], limit=deps.settings.autoreply_max_rows)
        if r.tier == "rules"  # a matched AI row is only ever sent by the AI pass
        and not _recheck_sensitive(deps, r)
    ]
    picked = pick_next(matched, deps.store.intents(now - WEEK), now, policy)
    if isinstance(picked, Wait):
        report.wait = picked.reason.value
        _note_wait(deps, report.wait)
        return report
    if not _spacing_ok(deps, now):
        report.wait = WAIT_SPACING
        _note_wait(deps, report.wait)
        return report
    working = await account.deps()
    if working is None:
        report.account_stopped = True
        return report
    row = picked.row
    report.send = await send_one(working, row, row.draft_text or "")
    _note_wait(deps, None)
    return report


async def run_autoreply_pass(deps: AutoreplyDeps) -> PassReport:
    """One pass. Never raises."""
    try:
        lock = try_lock(pass_lock_path(deps.state_dir))
    except OSError:
        return PassReport(error=True)
    if lock is None:
        return PassReport(busy=True)
    try:
        return await _pass(deps)
    except Exception:
        _log.warning("autoreply pass failed")
        return PassReport(error=True)
    finally:
        lock.release()
