"""Comment moderation writes: reply_to_comment, set_comment_hidden, delete_comment.

Thin shells over the write guard (capability gate, caps, pacing, approval, audit). reply_to_comment was
verified live (2026-11-23) and set_comment_hidden both ways (2026-11-24); delete stays EXPERIMENTAL, not
tested live. One comment at a time, one
request per write, never retried. Comments cannot be edited, so there is no edit tool. The text and
username of the target comment come from other people: they are read only as UntrustedText and are
never an input to any decision except the local checks below (hidden, live, parent).
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from pydantic import Field

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.engage.text import COMMENT_REPLY_MAX_CHARS, reply_text_problems
from feedhelm_mcp.graph.errors import GraphError
from feedhelm_mcp.graph.untrusted import UntrustedText, untrusted
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.models import Preview, WriteOutcome, WriteRequest
from feedhelm_mcp.safety.payload import derived_key
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError
from feedhelm_mcp.services.comment_reply import post_reply
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.inputs import CommentText, ConfirmToken, DryRun, IdemKey, NumericId
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.target_ids import numeric_id, target_fields
from feedhelm_mcp.tools.write_result import WriteResult, to_write_result

COMMENTS_PERMISSION: Final = "instagram_manage_comments"
COMMENT_STATE_FIELDS: Final = "id,hidden,parent_id,timestamp,text,username,media{id,media_product_type}"
# Unverified (confirm live): live-video comments are not supported by these endpoints. Unverified.
LIVE_PRODUCT_TYPE: Final = "LIVE"
PREVIEW_TEXT_MAX: Final = 280
USERNAME_MAX: Final = 60
_ENUM: Final = re.compile(r"^[A-Z_]{1,40}$")
_ID: Final = re.compile(r"^\d{1,32}$")
_STAMP: Final = re.compile(r"^\d{4}-\d{2}-\d{2}T[0-9:.+\-Z]{1,32}$")

REPLY_DESCRIPTION = describe(
    "Posts one public reply to one comment, one comment at a time. Replying to a reply lands under "
    "the top-level comment. A hidden comment and comments on live videos are refused. Comments "
    "cannot be edited, so a wrong reply can only be deleted. Use dry_run first to see the comment, "
    "its ids (comment and post) and the reply.",
    write=True,
    untrusted=True,
)
HIDE_DESCRIPTION = describe(
    "Hides or shows one comment, one comment at a time, then reads its state back by comment id and "
    "reports it as hidden (true, false or not returned). A hidden comment stays visible to the person "
    "who wrote it but is not listed by list_comments or list_comment_replies, so keep its id: it is in "
    "the result and in list_audit_log. To show it again, call this tool with hidden=false. Comments on "
    "live videos are refused. Comments cannot be edited. Use dry_run first to see the comment and its "
    "current state.",
    write=True,
    untrusted=True,
)
DELETE_DESCRIPTION = describe(
    "Deletes one comment, one comment at a time. This is final and cannot be undone. Comments on "
    "live videos are refused. Comments cannot be edited, so deleting is the only way to remove a "
    "wrong one. Use dry_run first to see which comment would be deleted.",
    write=True,
    untrusted=True,
)


class CommentWriteResult(WriteResult):
    warnings: list[str] = Field(default_factory=list)
    # set_comment_hidden only: the state as read back by id after the write. `hidden` is None unless
    # read_back is "read"; read_back is "not_returned" (answer without the field) or "unavailable".
    hidden: bool | None = None
    read_back: str | None = None


@dataclass(frozen=True)
class _Target:
    hidden: bool | None
    media_id: str | None
    parent_id: str | None
    product_type: str | None
    timestamp: str | None
    text: UntrustedText | None
    username: UntrustedText | None


def _parse_target(body: Mapping[str, object]) -> _Target:
    media = body.get("media")
    product = media.get("media_product_type") if isinstance(media, dict) else None
    parent = body.get("parent_id")
    stamp = body.get("timestamp")
    hidden = body.get("hidden")
    return _Target(
        hidden=hidden if isinstance(hidden, bool) else None,
        media_id=numeric_id(media.get("id")) if isinstance(media, dict) else None,
        parent_id=parent if isinstance(parent, str) and _ID.match(parent) else None,
        product_type=product if isinstance(product, str) and _ENUM.match(product) else None,
        timestamp=stamp if isinstance(stamp, str) and _STAMP.match(stamp) else None,
        text=untrusted("comment", body.get("text"), PREVIEW_TEXT_MAX),
        username=untrusted("username", body.get("username"), USERNAME_MAX),
    )


async def _read_target(rt: ReadRuntime, comment_id: str, ig: str) -> _Target:
    response = await rt.reader().get(comment_id, params={"fields": COMMENT_STATE_FIELDS}, account_key=ig)
    return _parse_target(response.data)


def _refuse_live(target: _Target) -> None:
    if target.product_type == LIVE_PRODUCT_TYPE:
        raise ToolProblem("engage.live_not_supported")


def _check_reply_text(text: str) -> None:
    for code, number in reply_text_problems(text):
        if code == "empty":
            raise ToolProblem("engage.text_empty")
        raise ToolProblem("engage.text_too_long", count=number, max=COMMENT_REPLY_MAX_CHARS)


def _result(outcome: WriteOutcome, rt: ReadRuntime, warnings: list[str]) -> CommentWriteResult:
    return CommentWriteResult(**to_write_result(outcome, rt.lang).model_dump(), warnings=warnings)


def _state(value: bool | None) -> str:
    return "unknown" if value is None else ("hidden" if value else "visible")


def _hide_note(read_hidden: bool | None, requested: bool, comment_id: str, lang: Lang) -> str:
    """Plain-language state line plus, after a hide, how to show the comment again."""
    unhide = t("engage.hide_how_to_unhide", lang, comment_id=comment_id)
    if read_hidden is None:
        state = t("engage.hide_state_unread", lang)
    elif read_hidden:
        state = t("engage.hide_read_back_hidden", lang)
    else:
        state = t("engage.hide_read_back_visible", lang)
    return f"{state} {unhide}" if requested else state


def comment_write_specs(rt: ReadRuntime, guard: GuardPort, settings: Settings) -> list[ToolSpec]:
    async def reply_to_comment(
        comment_id: NumericId,
        text: CommentText,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> CommentWriteResult:
        _check_reply_text(text)
        ig = rt.require_ig_user_id()
        target = await _read_target(rt, comment_id, ig)  # one GET; nothing is sent yet
        _refuse_live(target)
        if target.hidden is True:
            raise ToolProblem("engage.reply_hidden_comment")

        async def preview(reader: ReadOnlyGraph) -> Preview:
            fields: dict[str, object] = {
                **target_fields(
                    comment_id=comment_id, media_id=target.media_id, parent_comment_id=target.parent_id
                ),
                "text": target.text,
                "username": target.username,
                "reply": text,
            }
            if target.parent_id is not None:
                fields["note"] = t("engage.reply_lands_under_top_level", rt.lang)
            return Preview(
                summary_key="write.dry_run", fields=fields, would_change=True, carries_untrusted=True
            )

        async def execute(writer: GraphWriter) -> str:
            return await post_reply(writer, comment_id, text, ig)

        args = {"comment_id": comment_id, "text": text}
        outcome = await guard.run(
            WriteRequest(tool="reply_to_comment", capability="comments", args=args),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key or derived_key("reply_to_comment", args),
        )
        return _result(outcome, rt, [])

    async def set_comment_hidden(
        comment_id: NumericId,
        hidden: bool,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> CommentWriteResult:
        ig = rt.require_ig_user_id()
        target = await _read_target(rt, comment_id, ig)
        _refuse_live(target)
        warnings: list[str] = []
        seen: dict[str, object] = {"hidden": None, "read_back": "unavailable"}

        async def preview(reader: ReadOnlyGraph) -> Preview:
            fields: dict[str, object] = {
                **target_fields(comment_id=comment_id, media_id=target.media_id),
                "current": _state(target.hidden),
                "requested": _state(hidden),
                "text": target.text,
                "username": target.username,
            }
            return Preview(
                summary_key="write.dry_run",
                fields=fields,
                would_change=target.hidden is not hidden,
                carries_untrusted=True,
            )

        async def execute(writer: GraphWriter) -> str:
            response = await writer.post(comment_id, data={"hide": hidden}, account_key=ig)
            if response.data.get("success") is not True:
                raise AmbiguousWriteError  # sent, but the answer was not a clear success
            try:
                back = await _read_target(rt, comment_id, ig)  # GET only, never fails the write
                seen["hidden"] = back.hidden
                seen["read_back"] = "read" if back.hidden is not None else "not_returned"
                confirmed = back.hidden is hidden
            except GraphError:
                confirmed = False  # the write happened; only the check failed
            if not confirmed:
                warnings.append(t("engage.hide_not_confirmed", rt.lang))
            return comment_id

        outcome = await guard.run(
            WriteRequest(
                tool="set_comment_hidden",
                capability="comments",
                args={"comment_id": comment_id, "hidden": hidden},
            ),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key,
        )
        result = _result(outcome, rt, warnings)
        if outcome.status != "done":
            return result
        read_hidden = seen["hidden"] if isinstance(seen["hidden"], bool) else None
        note = _hide_note(read_hidden, hidden, comment_id, rt.lang)
        return result.model_copy(
            update={
                "hidden": read_hidden,
                "read_back": str(seen["read_back"]),
                "message": f"{result.message} {note}",
            }
        )

    async def delete_comment(
        comment_id: NumericId,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> CommentWriteResult:
        ig = rt.require_ig_user_id()
        target = await _read_target(rt, comment_id, ig)
        _refuse_live(target)

        async def preview(reader: ReadOnlyGraph) -> Preview:
            fields: dict[str, object] = {
                **target_fields(comment_id=comment_id, media_id=target.media_id),
                "text": target.text,
                "username": target.username,
                "timestamp": target.timestamp,
                "warning": t("engage.delete_comment_is_final", rt.lang),
            }
            return Preview(
                summary_key="write.dry_run", fields=fields, would_change=True, carries_untrusted=True
            )

        async def execute(writer: GraphWriter) -> str:
            response = await writer.delete(comment_id, account_key=ig)
            if response.data.get("success") is not True:
                raise AmbiguousWriteError  # sent, but the answer was not a clear success
            return comment_id

        outcome = await guard.run(
            WriteRequest(tool="delete_comment", capability="comments", args={"comment_id": comment_id}),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key,
        )
        return _result(outcome, rt, [])

    return [
        ToolSpec(
            name="reply_to_comment",
            title=title("Reply to a comment"),
            description=REPLY_DESCRIPTION,
            fn=reply_to_comment,
            read_only=False,
            destructive=False,
            idempotent=False,
            untrusted_output=True,
            capability="comments",
            permission=COMMENTS_PERMISSION,
        ),
        ToolSpec(
            name="set_comment_hidden",
            title=title("Hide or show a comment"),
            description=HIDE_DESCRIPTION,
            fn=set_comment_hidden,
            read_only=False,
            destructive=False,
            idempotent=False,
            untrusted_output=True,
            capability="comments",
            permission=COMMENTS_PERMISSION,
        ),
        ToolSpec(
            name="delete_comment",
            title=title("Delete a comment"),
            description=DELETE_DESCRIPTION,
            fn=delete_comment,
            read_only=False,
            destructive=True,
            idempotent=False,
            untrusted_output=True,
            capability="comments",
            permission=COMMENTS_PERMISSION,
        ),
    ]
