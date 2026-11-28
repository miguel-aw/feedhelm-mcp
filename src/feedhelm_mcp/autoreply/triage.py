"""Triage: turn new inbox rows into skipped, waiting or matched. Nothing is sent from here.

Order is fixed: the text screens (non-text, link, mention) run strictly before any rule, then skip
rules, then rules in file order. A match stores the rendered reply and its hash on the row; no match
stays waiting for the person (Tier 2). An invalid or missing rules file matches nothing at all.
Comment text never leaves this module except as a normalised window handed to the matcher; audit
lines carry ids, codes, lengths and hashes only.
"""

from dataclasses import dataclass
from typing import Final

from feedhelm_mcp.autoreply import sensitive
from feedhelm_mcp.autoreply.commenter import commenter_key
from feedhelm_mcp.autoreply.deps import AutoreplyDeps
from feedhelm_mcp.autoreply.hashing import reply_hash
from feedhelm_mcp.autoreply.model import (
    REASON_LEFT_FOR_YOU,
    REASON_NOT_ALLOWED,
    AutoreplyPolicy,
    InboxRow,
    InboxState,
    NeedsHuman,
    SkipReason,
    needs_human_reason,
)
from feedhelm_mcp.autoreply.observe import TOOL_MATCH, TOOL_SKIP, TOOL_WAIT, LineBudget, observe
from feedhelm_mcp.autoreply.policy import expired_rows
from feedhelm_mcp.autoreply.rules import Outcome, RuleSet, match, never_hits, render_template
from feedhelm_mcp.autoreply.rules_file import RulesFileResult
from feedhelm_mcp.autoreply.screens import has_link, has_mention, normalize

KEY_LAST_VARIANT: Final = "last_variant"
KEY_TRIAGE_SHA: Final = "triage_sha"
KEY_INVALID_SHA: Final = "invalid_sha"
REASON_NO_MATCH: Final = "no_match"
REASON_RULES_INVALID: Final = "rules_invalid"


@dataclass
class TriageReport:
    matched: int = 0
    waiting: int = 0
    skipped: int = 0
    needs_human: int = 0
    expired: int = 0
    rules_invalid: bool = False


def _payload(
    row: InboxRow, sha: str | None, reason: str | None = None, rule_id: str | None = None
) -> dict[str, object]:
    payload: dict[str, object] = {
        "comment_id": row.comment_id,
        "media_id": row.media_id,
        "text_len": row.text_len,
    }
    if row.text_sha is not None:
        payload["text_sha"] = row.text_sha
    if reason is not None:
        payload["reason"] = reason
    if rule_id is not None:
        payload["rule_id"] = rule_id
    person = commenter_key(row.username_key)
    if person is not None:
        payload["person"] = person
    if sha is not None:
        payload["rules_sha"] = sha
    return payload


def _text_screen(normalized: str) -> SkipReason | None:
    if not normalized:
        return SkipReason.NO_TEXT
    if has_link(normalized):
        return SkipReason.HAS_LINK
    if has_mention(normalized):
        return SkipReason.HAS_MENTION
    return None


def _previous_variant(deps: AutoreplyDeps) -> int | None:
    raw = deps.store.kv_get(KEY_LAST_VARIANT)
    return int(raw) if raw is not None and raw.isdigit() else None


def _park(
    deps: AutoreplyDeps,
    row: InboxRow,
    sha: str | None,
    report: TriageReport,
    budget: LineBudget,
    code: NeedsHuman | None,
) -> bool:
    """Leave the comment for the person with a plain reason. False when there is nothing to park."""
    if code is None:
        return False
    reason = needs_human_reason(code)
    deps.store.mark_needs_human(row.comment_id, reason)
    budget.emit(TOOL_WAIT, _payload(row, sha, reason))
    report.needs_human += 1
    return True


def _person_gate(
    deps: AutoreplyDeps,
    rules: RuleSet,
    row: InboxRow,
    sha: str | None,
    report: TriageReport,
    budget: LineBudget,
) -> bool:
    """The person's deny and allow lists. Deny skips; a non-empty allow list leaves everyone else to you."""
    key = commenter_key(row.username_key)
    if key is not None and key in rules.people.deny:
        deps.store.mark_skipped(row.comment_id, SkipReason.PERSON_DENIED.value)
        budget.emit(TOOL_SKIP, _payload(row, sha, SkipReason.PERSON_DENIED.value))
        report.skipped += 1
        return True
    if rules.people.allow and (key is None or key not in rules.people.allow):
        deps.store.mark_triaged(row.comment_id, REASON_NOT_ALLOWED)
        budget.emit(TOOL_WAIT, _payload(row, sha, REASON_NOT_ALLOWED))
        report.waiting += 1
        return True
    return False


def _triage_row(
    deps: AutoreplyDeps,
    rules: RuleSet,
    row: InboxRow,
    sha: str | None,
    report: TriageReport,
    budget: LineBudget,
) -> None:
    store = deps.store
    if row.text is None:  # purged: nothing to match against
        store.mark_triaged(row.comment_id, REASON_NO_MATCH)
        report.waiting += 1
        return
    normalized = normalize(row.text)
    if normalized and _park(deps, row, sha, report, budget, sensitive.check(normalized)):
        return  # a built-in screen: always on, checked before links, people and rules
    screened = _text_screen(normalized)
    if screened is not None:
        store.mark_skipped(row.comment_id, screened.value)
        budget.emit(TOOL_SKIP, _payload(row, sha, screened.value))
        report.skipped += 1
        return
    if _person_gate(deps, rules, row, sha, report, budget):
        return
    if never_hits(rules, normalized) and _park(deps, row, sha, report, budget, NeedsHuman.PERSON_RULE):
        return
    decision = match(rules, normalized, row.comment_id, _previous_variant(deps))
    if decision.outcome is Outcome.SKIP:
        store.mark_skipped(row.comment_id, SkipReason.SKIP_RULE.value, decision.rule_id)
        budget.emit(TOOL_SKIP, _payload(row, sha, SkipReason.SKIP_RULE.value, decision.rule_id))
        report.skipped += 1
        return
    if decision.outcome is Outcome.NONE or decision.template is None or decision.rule_id is None:
        reason = REASON_LEFT_FOR_YOU if rules.only_reply_when else REASON_NO_MATCH
        store.mark_triaged(row.comment_id, reason)
        budget.emit(TOOL_WAIT, _payload(row, sha, reason))
        report.waiting += 1
        return
    reply = render_template(decision.template, row.username_key)
    if isinstance(reply, SkipReason):
        store.mark_skipped(row.comment_id, reply.value, decision.rule_id)
        budget.emit(TOOL_SKIP, _payload(row, sha, reply.value, decision.rule_id))
        report.skipped += 1
        return
    store.set_matched(row.comment_id, decision.rule_id, reply_hash(reply), reply)
    if decision.variant is not None:
        store.kv_set(KEY_LAST_VARIANT, str(decision.variant))
    budget.emit(TOOL_MATCH, _payload(row, sha, rule_id=decision.rule_id))
    report.matched += 1


def _note_invalid(deps: AutoreplyDeps, rules: RulesFileResult) -> None:
    label = rules.sha or rules.status
    if deps.store.kv_get(KEY_INVALID_SHA) != label:
        deps.store.kv_set(KEY_INVALID_SHA, label)
        payload: dict[str, object] = {"reason": REASON_RULES_INVALID}
        if rules.sha is not None:
            payload["rules_sha"] = rules.sha
        observe(deps.audit, TOOL_WAIT, payload)


def triage(deps: AutoreplyDeps, rules_file: RulesFileResult) -> TriageReport:
    store = deps.store
    now = deps.clock()
    report = TriageReport()
    budget = LineBudget(deps.audit)
    policy = AutoreplyPolicy.from_settings(deps.settings)
    rows = store.rows_in_states(
        [InboxState.WAITING, InboxState.MATCHED, InboxState.DRAFTED], limit=deps.settings.autoreply_max_rows
    )
    expired = set(expired_rows(rows, now, policy))
    for row in rows:
        if row.comment_id in expired and store.mark_skipped(row.comment_id, SkipReason.TOO_OLD.value):
            budget.emit(TOOL_SKIP, _payload(row, rules_file.sha, SkipReason.TOO_OLD.value))
            report.expired += 1
    if rules_file.rules is None:
        report.rules_invalid = True
        _note_invalid(deps, rules_file)
        budget.close(TOOL_SKIP)
        return report
    sha = rules_file.sha or ""
    changed = store.kv_get(KEY_TRIAGE_SHA) != sha
    todo = [
        r
        for r in rows
        if r.state is InboxState.WAITING and r.comment_id not in expired and (changed or r.reason is None)
    ]
    for row in todo:
        _triage_row(deps, rules_file.rules, row, rules_file.sha, report, budget)
    store.kv_set(KEY_TRIAGE_SHA, sha)
    budget.close(TOOL_SKIP)
    return report
