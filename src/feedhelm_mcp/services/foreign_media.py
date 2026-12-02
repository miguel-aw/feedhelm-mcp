"""Posts written by other accounts: the account's tags edge and its collaborative media.

Everything here is GET-only and no i18n. Captions and usernames belong to other people, so both are
returned as UntrustedText. Links to media files (media_url, thumbnail_url) are never requested, so
nothing in the output is a file link; the permalink is Meta's own page address. Only the opaque `after`
cursor is surfaced; Meta-built paging URLs are never returned or followed.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE, UntrustedText, untrusted
from feedhelm_mcp.services.paging import after_cursor, next_cursor, valid_cursor
from feedhelm_mcp.services.rawfields import int_field, text_field, timestamp_field
from feedhelm_mcp.services.reader import GraphReader

FOREIGN_PAGE_MAX: Final = 25
FOREIGN_PAGE_DEFAULT: Final = 10
FOREIGN_CAPTION_CHARS: Final = 600
USERNAME_MAX_CHARS: Final = 100

TAG_FIELDS: Final = (
    "id,caption,media_type,media_product_type,permalink,timestamp,username,like_count,comments_count"
)
COLLAB_FIELDS: Final = TAG_FIELDS + ",total_like_count,total_comments_count,total_views_count"


class ForeignMedia(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    media_type: str | None = None
    media_product_type: str | None = None
    permalink: str | None = None
    timestamp: datetime | None = None
    like_count: int | None = None
    comments_count: int | None = None
    total_like_count: int | None = None
    total_comments_count: int | None = None
    total_views_count: int | None = None
    view_count: int | None = None
    caption: UntrustedText | None = None
    username: UntrustedText | None = None


class ForeignMediaPage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    items: list[ForeignMedia]
    next_cursor: str | None = None
    untrusted_notice: str = UNTRUSTED_NOTICE


def parse_foreign_media(raw: Mapping[str, Any]) -> ForeignMedia:
    return ForeignMedia(
        id=str(raw.get("id", "")),
        media_type=text_field(raw, "media_type"),
        media_product_type=text_field(raw, "media_product_type"),
        permalink=text_field(raw, "permalink"),
        timestamp=timestamp_field(raw),
        like_count=int_field(raw, "like_count"),
        comments_count=int_field(raw, "comments_count"),
        total_like_count=int_field(raw, "total_like_count"),
        total_comments_count=int_field(raw, "total_comments_count"),
        total_views_count=int_field(raw, "total_views_count"),
        view_count=int_field(raw, "view_count"),
        caption=untrusted("caption", raw.get("caption"), FOREIGN_CAPTION_CHARS),
        username=untrusted("username", raw.get("username"), USERNAME_MAX_CHARS),
    )


def parse_media_rows(body: Mapping[str, Any]) -> list[ForeignMedia]:
    rows = body.get("data")
    return [parse_foreign_media(r) for r in rows if isinstance(r, Mapping)] if isinstance(rows, list) else []


def page_params(fields: str | None, limit: int, after: str | None) -> dict[str, str | int]:
    if not 1 <= limit <= FOREIGN_PAGE_MAX:
        raise ValueError(f"limit must be between 1 and {FOREIGN_PAGE_MAX}")
    params: dict[str, str | int] = {"limit": limit}
    if fields is not None:
        params["fields"] = fields
    if after is not None:
        if not valid_cursor(after):
            raise ValueError("cursor has an invalid format")
        params["after"] = after
    return params


async def list_tagged_media(
    client: GraphReader, ig_user_id: str, *, limit: int, after: str | None
) -> ForeignMediaPage:
    """GET /{ig}/tags. Meta documents cursors without a `next` link for this edge."""
    params = page_params(TAG_FIELDS, limit, after)
    response = await client.get(ig_user_id, "tags", params=params, account_key=ig_user_id)
    return ForeignMediaPage(items=parse_media_rows(response.data), next_cursor=after_cursor(response.data))


async def list_collaborative_media(
    client: GraphReader, ig_user_id: str, *, limit: int, after: str | None
) -> ForeignMediaPage:
    """GET /{ig}/collaborative_media: other accounts' posts where this account is an accepted collaborator."""
    params = page_params(COLLAB_FIELDS, limit, after)
    response = await client.get(ig_user_id, "collaborative_media", params=params, account_key=ig_user_id)
    # Meta's sample for this edge carries a `next` link, so the usual rule applies.
    return ForeignMediaPage(items=parse_media_rows(response.data), next_cursor=next_cursor(response.data))
