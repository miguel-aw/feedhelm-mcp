"""The one place a public reply can happen: intent first, at most once, resolved by readback.

Order for one reply: kill switch, pre-send readback of the thread, claim (matched to sending with
the intent time, one transaction, before any Meta write), kill switch again, then the write guard
bound to exactly this stored reply. An ambiguous outcome leaves the row `sending`; the resolver
settles it later as replied (own reply found) or unknown, and NEVER sends it again. Only guard
problems that prove nothing was sent give the claim back.

No comment text and no reply text goes into an exception, a log or an audit line here: ids, codes,
lengths and hashes only.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from feedhelm_mcp.autoreply.deps import AutoreplyDeps
from feedhelm_mcp.autoreply.guard_port import AutoReplyGuard, idempotency_key_for
from feedhelm_mcp.autoreply.hashing import reply_hash
from feedhelm_mcp.autoreply.killswitch import paused
from feedhelm_mcp.autoreply.model import InboxRow, InboxState, SkipReason
from feedhelm_mcp.autoreply.observe import TOOL_GATE, TOOL_RESOLVE, TOOL_SKIP, observe
from feedhelm_mcp.autoreply.stop import Stop, graph_stop
from feedhelm_mcp.graph.errors import GraphError
from feedhelm_mcp.runner import blocks
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.guard import CAP_REACHED, OUTCOME_UNKNOWN
from feedhelm_mcp.safety.models import Preview, WriteRequest
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.wiring import BUSY_SCHEDULED, GuardPort
from feedhelm_mcp.safety.write_pacer import WriteBlocked
from feedhelm_mcp.services.comment_reply import post_reply
from feedhelm_mcp.services.comments import Comment, CommentPage, list_replies

READBACK_LIMIT: Final = 50
TIMESTAMP_SLACK_SECONDS: Final = 120
REPLY_TOOL: Final = "reply_to_comment"
REASON_TEXT_CHANGED: Final = "text_changed"
REASON_ACCOUNT_LOCKED: Final = "account_locked"
KEY_BLOCKED_LOCK: Final = "write.blocked_account_lock"
KEY_AUDIT_UNAVAILABLE: Final = "write.audit_unavailable"
_WRITE_DUPLICATE: Final = "write.duplicate"


class SendOutcome(StrEnum):
    REPLIED = "replied"
    SKIPPED = "skipped"
    PAUSED = "paused"
    LOST_RACE = "lost_race"
    REFUNDED = "refunded"
    FAILED = "failed"
    UNKNOWN_PENDING = "unknown_pending"
    HALTED = "halted"
    RATE_LIMITED = "rate_limited"
    READ_FAILED = "read_failed"


@dataclass(frozen=True)
class ResolveReport:
    replied: int = 0
    unknown: int = 0
    waiting: int = 0


def _stopped(deps: AutoreplyDeps) -> bool:
    """Kill switch, persisted halt or timed block: any of them means no reply right now."""
    if paused(deps.state_dir, deps.store, runner_halted=blocks.halted(deps.sched)):
        return True
    return blocks.block_active(deps.sched, deps.clock())


def _graph_stop(deps: AutoreplyDeps, exc: GraphError) -> SendOutcome | None:
    """Persist what a Graph answer means for the whole loop; None when it only affects this call."""
    match graph_stop(deps, exc):
        case Stop.HALTED:
            return SendOutcome.HALTED
        case Stop.RATE_LIMITED:
            return SendOutcome.RATE_LIMITED
        case Stop.TOKEN:
            return SendOutcome.READ_FAILED
        case None:
            return None


def _own_name(comment: Comment) -> str | None:
    return None if comment.username is None else comment.username.text.casefold()


def _has_own_reply(page: CommentPage, own: str) -> bool:
    return any(_own_name(reply) == own.casefold() for reply in page.items)


def _is_ours(reply: Comment, own: str, intent_at: float, digest: str) -> bool:
    if _own_name(reply) != own.casefold():
        return False
    stamp = reply.timestamp
    recent = stamp is not None and stamp.timestamp() >= intent_at - TIMESTAMP_SLACK_SECONDS
    same_text = reply.text is not None and reply_hash(reply.text.text) == digest
    return recent or same_text


def _skip(deps: AutoreplyDeps, comment_id: str, reason: str) -> SendOutcome:
    deps.store.mark_skipped(comment_id, reason)
    observe(deps.audit, TOOL_SKIP, {"comment_id": comment_id, "reason": reason, "rules_sha": deps.rules_sha})
    return SendOutcome.SKIPPED


def _gate_line(deps: AutoreplyDeps, comment_id: str, reason: str) -> None:
    observe(deps.audit, TOOL_GATE, {"comment_id": comment_id, "reason": reason})


async def _readback(deps: AutoreplyDeps, comment_id: str) -> CommentPage | SendOutcome:
    try:
        return await list_replies(
            deps.reader(), comment_id, deps.ig_user_id, limit=READBACK_LIMIT, after=None
        )
    except GraphError as exc:
        return _graph_stop(deps, exc) or SendOutcome.READ_FAILED


async def _preview(reader: ReadOnlyGraph) -> Preview:
    return Preview(summary_key="write.dry_run")  # never reached: the autopilot never dry-runs


def _refund(deps: AutoreplyDeps, comment_id: str, outcome: SendOutcome) -> SendOutcome:
    deps.store.refund_to_matched(comment_id)
    return outcome


def _problem_outcome(deps: AutoreplyDeps, comment_id: str, exc: SafetyProblem) -> SendOutcome:
    """Map a guard problem. Only OUTCOME_UNKNOWN can follow a send; every other key is before it."""
    now = deps.clock()
    key = exc.key
    if key == OUTCOME_UNKNOWN:
        return SendOutcome.UNKNOWN_PENDING
    if key == KEY_BLOCKED_LOCK:
        blocks.halt(deps.sched)
        return _refund(deps, comment_id, SendOutcome.HALTED)
    if isinstance(exc, WriteBlocked):
        minutes = exc.fields.get("minutes")
        seconds = float(minutes) * 60.0 if isinstance(minutes, int | float) else None
        blocks.set_block(deps.sched, blocks.BLOCK_RATE_LIMIT, now, seconds)
        return _refund(deps, comment_id, SendOutcome.RATE_LIMITED)
    if key == CAP_REACHED:
        minutes = exc.fields.get("minutes")
        seconds = float(minutes) * 60.0 if isinstance(minutes, int | float) else None
        blocks.set_block(deps.sched, blocks.BLOCK_CAP, now, seconds)
        return _refund(deps, comment_id, SendOutcome.REFUNDED)
    if key in (BUSY_SCHEDULED, KEY_AUDIT_UNAVAILABLE):
        return _refund(deps, comment_id, SendOutcome.REFUNDED)
    deps.store.finish_failed(comment_id, key)  # a guard binding or key problem: a bug, not a retry
    return SendOutcome.FAILED


def _graph_failure(deps: AutoreplyDeps, comment_id: str, exc: GraphError) -> SendOutcome:
    """A definite Graph answer: the reply was not posted. Never retried here."""
    stop = _graph_stop(deps, exc)
    if stop is SendOutcome.RATE_LIMITED:
        return _refund(deps, comment_id, stop)  # Meta refused it; the timed block holds the loop
    reason = REASON_ACCOUNT_LOCKED if stop is SendOutcome.HALTED else exc.kind.value
    deps.store.finish_failed(comment_id, reason)
    return stop or SendOutcome.FAILED


type GuardFactory = Callable[[GuardPort, str, str], GuardPort]
"""Binds the real guard to one stored reply: (inner guard, comment id, reply hash) -> bound guard."""


def _rules_guard(inner: GuardPort, comment_id: str, digest: str) -> GuardPort:
    return AutoReplyGuard(inner, comment_id, digest)


async def _guarded_post(
    deps: AutoreplyDeps, row: InboxRow, text: str, guard_factory: GuardFactory
) -> SendOutcome:
    comment_id = row.comment_id
    guard = guard_factory(deps.guard, comment_id, reply_hash(text))

    async def execute(writer: GraphWriter) -> str:
        return await post_reply(writer, comment_id, text, deps.ig_user_id)

    request = WriteRequest(
        tool=REPLY_TOOL, capability="comments", args={"comment_id": comment_id, "text": text}
    )
    try:
        outcome = await guard.run(
            request,
            preview=_preview,
            execute=execute,
            dry_run=False,
            confirm_token=None,
            idempotency_key=idempotency_key_for(comment_id),
        )
    except SafetyProblem as exc:
        return _problem_outcome(deps, comment_id, exc)
    except GraphError as exc:
        return _graph_failure(deps, comment_id, exc)
    except Exception:
        return SendOutcome.UNKNOWN_PENDING
    if outcome.status == "done" or (
        outcome.status == "duplicate" and outcome.message_key == _WRITE_DUPLICATE
    ):
        deps.store.finish_replied(comment_id, outcome.result_id)
        return SendOutcome.REPLIED
    if outcome.status == "duplicate":
        return SendOutcome.UNKNOWN_PENDING  # in flight or unknown from an earlier try: never resend
    deps.store.finish_failed(comment_id, outcome.status)
    return SendOutcome.FAILED


async def send_one(
    deps: AutoreplyDeps, row: InboxRow, text: str, *, guard_factory: GuardFactory = _rules_guard
) -> SendOutcome:
    """Send the stored reply for one matched row, at most once. `text` must hash to the row's reply hash.

    The same intent-first sequence serves both tiers; only the guard that binds the reply differs."""
    comment_id = row.comment_id
    current = deps.store.get(comment_id)
    if current is None or current.state is not InboxState.MATCHED:
        return SendOutcome.LOST_RACE
    digest = reply_hash(text)
    if current.reply_hash != digest:
        return _skip(deps, comment_id, REASON_TEXT_CHANGED)
    if _stopped(deps):
        _gate_line(deps, comment_id, "paused")
        return SendOutcome.PAUSED
    if deps.own_username is None:
        return _skip(deps, comment_id, SkipReason.REPLY_STATE_UNKNOWN.value)
    page = await _readback(deps, comment_id)
    if isinstance(page, SendOutcome):
        return page
    if _has_own_reply(page, deps.own_username):
        return _skip(deps, comment_id, SkipReason.ALREADY_REPLIED.value)
    if page.next_cursor is not None:
        return _skip(deps, comment_id, SkipReason.REPLY_STATE_UNKNOWN.value)
    if not deps.store.claim_for_send(comment_id, digest):  # the intent: committed before any write
        return SendOutcome.LOST_RACE
    if _stopped(deps):  # the person may have paused during the readback; the resolver settles the row
        _gate_line(deps, comment_id, "paused")
        return SendOutcome.PAUSED
    return await _guarded_post(deps, current, text, guard_factory)


async def resolve_sending(deps: AutoreplyDeps) -> ResolveReport:
    """Settle rows left `sending`: replied when our reply is on the thread, unknown after the window.

    Reads only. It never sends and never moves a row back to matched.
    """
    settings = deps.settings
    replied = unknown = waiting = 0
    pending = deps.store.rows_in_states([InboxState.SENDING])
    for index, row in enumerate(pending):
        now = deps.clock()
        intent_at = row.intent_at if row.intent_at is not None else row.updated_at
        age = now - intent_at
        if age < settings.autoreply_resolve_after_seconds:
            waiting += 1
            continue
        found = None
        if deps.own_username is not None:
            page = await _readback(deps, row.comment_id)
            if isinstance(page, SendOutcome):  # a lock or rate limit: stop reading, keep the rest waiting
                waiting += len(pending) - index
                break
            digest = row.reply_hash or ""
            found = next((r for r in page.items if _is_ours(r, deps.own_username, intent_at, digest)), None)
        if found is not None:
            deps.store.finish_replied(row.comment_id, found.id)
            observe(deps.audit, TOOL_RESOLVE, {"comment_id": row.comment_id, "reason": "replied"})
            replied += 1
        elif age >= settings.autoreply_unknown_after_seconds:
            deps.store.mark_unknown(row.comment_id)
            observe(deps.audit, TOOL_RESOLVE, {"comment_id": row.comment_id, "reason": "unknown"})
            unknown += 1
        else:
            waiting += 1
    return ResolveReport(replied, unknown, waiting)
