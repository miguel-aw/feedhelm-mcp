"""One Tier 3 pass: pick one waiting comment, ask the drafter, check the draft, store it or send it.

The pass receives a ReplyDrafter, a ReplySender (one method) and the inbox: it has no guard, no
runtime, no Graph client and no tool, so the only thing a model's words can ever cause is one public
reply, through the sender, after the harness accepted them. Draft mode (the default) stores the checked
draft for the person and sends nothing; send mode (the second typed phrase) replies, at most one per
pass, under the tighter AI caps. No comment text, username or draft is written to any audit line: ids,
codes, lengths and hashes only.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from feedhelm_mcp.autoreply import sensitive
from feedhelm_mcp.autoreply.ai.harness import HarnessPolicy, draft_is_sendable
from feedhelm_mcp.autoreply.ai.port import DraftRequest, ReplyDrafter, ReplySender
from feedhelm_mcp.autoreply.hashing import reply_hash
from feedhelm_mcp.autoreply.limits import person_block
from feedhelm_mcp.autoreply.model import (
    AiReport,
    AutoreplyPolicy,
    InboxRow,
    InboxState,
    Intent,
    SkipReason,
    needs_human_reason,
)
from feedhelm_mcp.autoreply.observe import TOOL_AI_DRAFT, TOOL_AI_SEND, TOOL_AI_SKIP
from feedhelm_mcp.autoreply.policy import jittered_interval
from feedhelm_mcp.autoreply.screens import normalize
from feedhelm_mcp.autoreply.status import AiMode
from feedhelm_mcp.autoreply.store import AutoreplyStore
from feedhelm_mcp.safety.caps import DAY_SECONDS, HOUR_SECONDS, wait_for_times

REASON_NO_MATCH: Final = "no_match"
WAIT_TIER1_FIRST: Final = "tier1_first"
WAIT_RULES_INVALID: Final = "rules_invalid"
STYLE_NOTE: Final = ""  # the rules file has no style field yet: the drafter gets none
_TEXT_SHA_LENGTH: Final = 16

type Observer = Callable[[str, dict[str, Any]], None]
type HarnessSource = Callable[[], HarnessPolicy | None]


@dataclass(frozen=True)
class AiPassConfig:
    mode: AiMode
    policy: AutoreplyPolicy  # the AI policy: tighter caps and a longer interval
    max_chars: int
    may_send: bool  # False when a rule reply already went out in this pass
    harness: HarnessSource  # read afresh each time; None means the rules file is unusable
    observe: Observer


def _payload(row: InboxRow, text: str | None = None, **extra: object) -> dict[str, Any]:
    payload: dict[str, Any] = {"comment_id": row.comment_id, "media_id": row.media_id, **extra}
    if text is not None:
        payload["text_len"] = len(text)
        payload["text_sha"] = reply_hash(text)[:_TEXT_SHA_LENGTH]
    return payload


def _candidates(store: AutoreplyStore, now: float, policy: AutoreplyPolicy) -> list[InboxRow]:
    """Comments the rules looked at and left waiting, inside the answer window, oldest first."""
    rows = store.rows_in_states([InboxState.WAITING])
    return [
        r
        for r in rows
        if r.reason == REASON_NO_MATCH
        and r.text is not None
        and now - r.commented_at <= policy.max_age_seconds
    ]


def _send_wait(row: InboxRow, intents: Sequence[Intent], now: float, policy: AutoreplyPolicy) -> str | None:
    """Why this reply may not go out yet: spacing over every tier, caps over the AI intents only."""
    if (blocked := person_block(intents, row, now, policy)) is not None:
        return blocked
    if intents:
        remaining = jittered_interval(row.comment_id, policy.min_interval_seconds) - (
            now - max(i.at for i in intents)
        )
        if remaining > 0:
            return "interval"
    ai_times = sorted(i.at for i in intents if i.tier == "ai")
    for reason, window, limit in (
        ("cap_hour", HOUR_SECONDS, policy.cap_hour),
        ("cap_day", DAY_SECONDS, policy.cap_day),
    ):
        if wait_for_times(ai_times, now, window, limit) is not None:
            return reason
    return None


async def _send(
    sender: ReplySender,
    store: AutoreplyStore,
    row: InboxRow,
    text: str,
    config: AiPassConfig,
    report: AiReport,
) -> AiReport:
    """Check the text once more with the current rules, then hand it to the one-method sender."""
    policy = config.harness()
    normalized = normalize(row.text or "")
    if policy is None or draft_is_sendable(text, normalized, policy):
        store.mark_skipped(row.comment_id, SkipReason.AI_REJECTED.value)
        config.observe(TOOL_AI_SKIP, _payload(row, text, reason=SkipReason.AI_REJECTED.value, n=1))
        report.rejected += 1
        return report
    outcome = await sender.send_reply(row.comment_id, text)
    config.observe(TOOL_AI_SEND, _payload(row, text, reason=outcome))
    report.sent = outcome
    return report


async def _leftover(
    sender: ReplySender | None, store: AutoreplyStore, config: AiPassConfig, report: AiReport, now: float
) -> AiReport | None:
    """A reply stored as matched (tier ai) whose send never started: finish it under the same rules."""
    row = next(
        (
            r
            for r in store.rows_in_states([InboxState.MATCHED])
            if r.tier == "ai" and r.draft_text is not None
        ),
        None,
    )
    if row is None or sender is None:
        return None
    wait = _send_wait(row, store.intents(now - DAY_SECONDS), now, config.policy)
    if wait is not None:
        report.wait = wait
        return report
    return await _send(sender, store, row, row.draft_text or "", config, report)


async def run_ai_pass(
    drafter: ReplyDrafter,
    sender: ReplySender | None,
    store: AutoreplyStore,
    config: AiPassConfig,
    clock: Callable[[], float],
) -> AiReport:
    """Draft (and in send mode send) at most one reply. `sender` is None whenever sending is not allowed."""
    report = AiReport()
    now = clock()
    sending = config.mode == "send"
    if sending and not config.may_send:
        report.wait = WAIT_TIER1_FIRST
        return report
    if sending and (finished := await _leftover(sender, store, config, report, now)) is not None:
        return finished
    intents = store.intents(now - DAY_SECONDS)
    chosen: InboxRow | None = None
    for row in _candidates(store, now, config.policy):
        wait = _send_wait(row, intents, now, config.policy) if sending else None
        if wait is None:
            chosen = row
            break
        report.wait = report.wait or wait
    if chosen is None:
        return report
    report.wait = None
    policy = config.harness()
    if policy is None:  # an unusable rules file: ask the model nothing
        report.wait = WAIT_RULES_INVALID
        return report
    normalized = normalize(chosen.text or "")
    human = sensitive.check(normalized)
    if human is not None:  # a sensitive comment is never given to the model: it is left for the person
        reason = needs_human_reason(human)
        store.mark_needs_human(chosen.comment_id, reason)
        config.observe(TOOL_AI_SKIP, _payload(chosen, reason=reason, n=1))
        report.rejected += 1
        return report
    result = await drafter.draft(DraftRequest.build(normalized, STYLE_NOTE, config.max_chars))
    if result.error is not None:
        store.mark_skipped(chosen.comment_id, SkipReason.AI_ERROR.value)
        config.observe(TOOL_AI_SKIP, _payload(chosen, reason=SkipReason.AI_ERROR.value, n=1))
        report.errors += 1
        return report
    reasons = draft_is_sendable(result.text, normalized, policy)
    if reasons or result.text is None:
        store.mark_skipped(chosen.comment_id, SkipReason.AI_REJECTED.value)
        config.observe(
            TOOL_AI_SKIP, _payload(chosen, result.text, reason=SkipReason.AI_REJECTED.value, n=len(reasons))
        )
        report.rejected += 1
        return report
    text = result.text
    digest = reply_hash(text)
    if not sending:
        if store.set_drafted(chosen.comment_id, digest, text):
            config.observe(TOOL_AI_DRAFT, _payload(chosen, text, reason="drafted"))
            report.drafted += 1
        return report
    if sender is None or not store.set_matched_ai(chosen.comment_id, digest, text):
        return report
    return await _send(sender, store, store.get(chosen.comment_id) or chosen, text, config, report)
