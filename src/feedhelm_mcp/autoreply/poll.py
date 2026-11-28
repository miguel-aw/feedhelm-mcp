"""The collector: GET only. New comments become screened, deduped inbox rows; nothing is sent here.

One media listing plus at most `autoreply_max_media` comment reads per poll, first page only (newest
first is assumed and confirmed at the live gate). Comment text is untrusted: it is capped at ingest,
screened before any rule can see it, and never reaches an audit line (ids, codes, length and hash
only). Nothing is retried inside a pass: an error is persisted (halt, timed block, token note) and
the poll ends without moving its clock, so the next due poll starts clean.
"""

from dataclasses import dataclass
from typing import Final

from feedhelm_mcp.autoreply import sensitive
from feedhelm_mcp.autoreply.deps import AutoreplyDeps
from feedhelm_mcp.autoreply.model import InboxState, SkipReason, needs_human_reason
from feedhelm_mcp.autoreply.observe import TOOL_GATE, TOOL_POLL, TOOL_SKIP, TOOL_WAIT, LineBudget, observe
from feedhelm_mcp.autoreply.screens import normalize, safe_username, screen
from feedhelm_mcp.autoreply.state_keys import KEY_LAST_POLL_AT
from feedhelm_mcp.autoreply.stop import graph_stop
from feedhelm_mcp.autoreply.store import AutoreplyStore, IngestResult
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.errors import GraphError
from feedhelm_mcp.services.comments import Comment, list_comments
from feedhelm_mcp.services.media import MEDIA_PAGE_MAX, MediaItem, list_media

COMMENT_PAGE_LIMIT: Final = 50
LIVE_PRODUCT_TYPE: Final = "LIVE"
MAX_ID_LENGTH: Final = 32
STOPPED_READ_FAILED: Final = "read_failed"


@dataclass
class PollReport:
    """Counts only. `stopped` is a code when the poll ended early."""

    media_read: int = 0
    ingested: int = 0
    duplicates: int = 0
    skipped: int = 0
    needs_human: int = 0
    rejected_ids: int = 0
    full: bool = False
    stopped: str | None = None


def poll_due(store: AutoreplyStore, now: float, settings: Settings) -> bool:
    raw = store.kv_get(KEY_LAST_POLL_AT)
    return raw is None or now - float(raw) >= settings.autoreply_poll_minutes * 60


def _is_id(value: str) -> bool:
    return value.isascii() and value.isdigit() and len(value) <= MAX_ID_LENGTH


def _media_to_read(deps: AutoreplyDeps, items: list[MediaItem], now: float) -> list[MediaItem]:
    window = deps.settings.autoreply_max_age_hours * 3600
    chosen: list[MediaItem] = []
    for item in items:
        if len(chosen) >= deps.settings.autoreply_max_media:
            break
        if not _is_id(item.id):
            continue
        known = deps.store.media_get(item.id)
        if known is None:
            young = item.timestamp is None or now - item.timestamp.timestamp() <= window
            if young:
                chosen.append(item)
        elif known[0] != item.comments_count:
            chosen.append(item)
    return chosen


def _has_own_reply(comment: Comment, own: str | None) -> bool:
    if own is None:
        return False
    return any(
        r.username is not None and r.username.text.casefold() == own.casefold() for r in comment.replies or []
    )


def _reason_for(
    deps: AutoreplyDeps, comment: Comment, live: bool, now: float, commented_at: float
) -> SkipReason | None:
    text = None if comment.text is None else comment.text.text
    username = None if comment.username is None else comment.username.text
    found = screen(
        text=text,
        username=username,
        hidden=bool(comment.hidden),
        is_live_media=live,
        own_username=deps.own_username,
        commented_at=commented_at,
        now=now,
        max_age_seconds=deps.settings.autoreply_max_age_hours * 3600,
    )
    if found is not None:
        return found
    if _has_own_reply(comment, deps.own_username):
        return SkipReason.ALREADY_REPLIED
    if comment.replies is not None and comment.more_replies:
        return SkipReason.REPLY_STATE_UNKNOWN  # more replies exist than the first page showed
    return None


_SURFACE_ANYWAY: Final = (None, SkipReason.HAS_LINK, SkipReason.HAS_MENTION)


def _human_reason(comment: Comment, reason: SkipReason | None) -> str | None:
    """A built-in sensitive screen on a comment that would otherwise be quietly skipped or matched.

    Links and mentions are skipped without a reply anyway, but a crisis or a threat must still reach the
    person, so those rows are parked as `needs_human` instead of being filed away.
    """
    if reason not in _SURFACE_ANYWAY or comment.text is None:
        return None
    found = sensitive.check(normalize(comment.text.text))
    return None if found is None else needs_human_reason(found)


def _ingest(
    deps: AutoreplyDeps,
    comment: Comment,
    item: MediaItem,
    reason: SkipReason | None,
    commented_at: float,
    human: str | None = None,
) -> IngestResult:
    username = None if comment.username is None else comment.username.text
    return deps.store.ingest(
        comment_id=comment.id,
        media_id=item.id,
        ig_user_id=deps.ig_user_id,
        username_key=safe_username(username),
        text=None if comment.text is None else comment.text.text,
        commented_at=commented_at,
        state=InboxState.WAITING if reason is None or human is not None else InboxState.SKIPPED,
        reason=human if human is not None else (None if reason is None else reason.value),
    )


def _record_skip(
    deps: AutoreplyDeps, budget: LineBudget, comment_id: str, media_id: str, reason: str
) -> None:
    row = deps.store.get(comment_id)
    payload: dict[str, object] = {"comment_id": comment_id, "media_id": media_id, "reason": reason}
    if row is not None:
        payload["text_len"] = row.text_len
        if row.text_sha is not None:
            payload["text_sha"] = row.text_sha
    budget.emit(TOOL_SKIP, payload)


def _read_comments(
    deps: AutoreplyDeps,
    comments: list[Comment],
    item: MediaItem,
    now: float,
    report: PollReport,
    budget: LineBudget,
) -> bool:
    """Store one page of comments. Returns False when the inbox is full and the poll must stop."""
    live = item.media_product_type == LIVE_PRODUCT_TYPE
    for comment in comments:
        if not _is_id(comment.id):
            report.rejected_ids += 1
            continue
        if comment.timestamp is None:
            report.rejected_ids += 1  # age is undecidable: never store it
            continue
        reason = _reason_for(deps, comment, live, now, comment.timestamp.timestamp())
        if reason is SkipReason.TOO_OLD:
            return True  # newest first: everything after this is older still
        human = _human_reason(comment, reason)
        result = _ingest(deps, comment, item, reason, comment.timestamp.timestamp(), human)
        if result is IngestResult.FULL:
            report.full = True
            return False
        if result is IngestResult.DUPLICATE:
            report.duplicates += 1
            continue
        report.ingested += 1
        if human is not None:
            report.needs_human += 1
            _record_skip(deps, budget, comment.id, item.id, human)
        elif reason is not None:
            report.skipped += 1
            _record_skip(deps, budget, comment.id, item.id, reason.value)
    return True


def _end_on_error(deps: AutoreplyDeps, report: PollReport, exc: GraphError) -> PollReport:
    stop = graph_stop(deps, exc)
    report.stopped = STOPPED_READ_FAILED if stop is None else stop.value
    observe(deps.audit, TOOL_GATE, {"reason": report.stopped})
    return report


async def run_poll(deps: AutoreplyDeps) -> PollReport:
    report = PollReport()
    now = deps.clock()
    try:
        page = await list_media(
            deps.reader(), deps.ig_user_id, deps.settings.graph_host, limit=MEDIA_PAGE_MAX, after=None
        )
    except GraphError as exc:
        return _end_on_error(deps, report, exc)
    budget = LineBudget(deps.audit)
    for item in _media_to_read(deps, page.items, now):
        try:
            comments = await list_comments(
                deps.reader(),
                item.id,
                deps.ig_user_id,
                limit=COMMENT_PAGE_LIMIT,
                after=None,
                include_replies=True,
            )
        except GraphError as exc:
            budget.close(TOOL_SKIP)
            return _end_on_error(deps, report, exc)
        report.media_read += 1
        if not _read_comments(deps, comments.items, item, now, report, budget):
            observe(deps.audit, TOOL_WAIT, {"reason": SkipReason.INBOX_FULL.value})
            break
        deps.store.media_set(item.id, item.comments_count)
    budget.close(TOOL_SKIP)
    if not report.full:
        deps.store.kv_set(KEY_LAST_POLL_AT, str(now))
    observe(deps.audit, TOOL_POLL, {"n": report.ingested})
    return report
