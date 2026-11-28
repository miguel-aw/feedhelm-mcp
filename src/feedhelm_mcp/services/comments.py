"""Comment reads: top-level comments on a post and replies to one comment. GET-only, no i18n.

Comment text and usernames are written by arbitrary Instagram users, so both are returned wrapped
as UntrustedText. Commenter account ids are never requested. Only the opaque `after` cursor is
surfaced; Meta-built paging URLs are neither returned nor followed. Bodies are never logged.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE, UntrustedText, untrusted
from feedhelm_mcp.services.paging import next_cursor, valid_cursor
from feedhelm_mcp.services.rawfields import flag_field, int_field, timestamp_field
from feedhelm_mcp.services.reader import GraphReader

COMMENT_PAGE_MAX: Final = 50
COMMENT_PAGE_DEFAULT: Final = 20
COMMENT_TEXT_MAX_CHARS: Final = 2200
USERNAME_MAX_CHARS: Final = 100

COMMENT_FIELDS: Final = "id,text,timestamp,username,like_count,hidden"
# Unverified: nested expansion is accepted on the comments edge.
REPLIES_EXPANSION: Final = "replies{" + COMMENT_FIELDS + "}"


class Comment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    timestamp: datetime | None = None
    like_count: int | None = None
    hidden: bool | None = None
    text: UntrustedText | None = None
    username: UntrustedText | None = None
    replies: list["Comment"] | None = None
    more_replies: bool = False


class CommentPage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    items: list[Comment]
    next_cursor: str | None = None
    untrusted_notice: str = UNTRUSTED_NOTICE


def _rows(body: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    rows = body.get("data")
    return [row for row in rows if isinstance(row, Mapping)] if isinstance(rows, list) else []


def parse_comment(raw: Mapping[str, Any]) -> Comment:
    nested = raw.get("replies")
    replies: list[Comment] | None = None
    more = False
    if isinstance(nested, Mapping):
        replies = [parse_comment(row) for row in _rows(nested)]
        more = next_cursor(nested) is not None
    return Comment(
        id=str(raw.get("id", "")),
        timestamp=timestamp_field(raw),
        like_count=int_field(raw, "like_count"),
        hidden=flag_field(raw, "hidden"),
        text=untrusted("comment", raw.get("text"), COMMENT_TEXT_MAX_CHARS),
        username=untrusted("username", raw.get("username"), USERNAME_MAX_CHARS),
        replies=replies,
        more_replies=more,
    )


def parse_comment_page(body: Mapping[str, Any]) -> CommentPage:
    return CommentPage(items=[parse_comment(row) for row in _rows(body)], next_cursor=next_cursor(body))


def _params(fields: str, limit: int, after: str | None) -> dict[str, str | int]:
    if not 1 <= limit <= COMMENT_PAGE_MAX:
        raise ValueError(f"limit must be between 1 and {COMMENT_PAGE_MAX}")
    params: dict[str, str | int] = {"fields": fields, "limit": limit}
    if after is not None:
        if not valid_cursor(after):
            raise ValueError("cursor has an invalid format")
        params["after"] = after
    return params


async def list_comments(
    client: GraphReader,
    media_id: str,
    ig_user_id: str,
    *,
    limit: int,
    after: str | None,
    include_replies: bool,
) -> CommentPage:
    fields = f"{COMMENT_FIELDS},{REPLIES_EXPANSION}" if include_replies else COMMENT_FIELDS
    params = _params(fields, limit, after)
    response = await client.get(media_id, "comments", params=params, account_key=ig_user_id)
    return parse_comment_page(response.data)


async def list_replies(
    client: GraphReader, comment_id: str, ig_user_id: str, *, limit: int, after: str | None
) -> CommentPage:
    params = _params(COMMENT_FIELDS, limit, after)
    response = await client.get(comment_id, "replies", params=params, account_key=ig_user_id)
    return parse_comment_page(response.data)
