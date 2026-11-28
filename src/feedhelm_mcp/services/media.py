"""Media reads: list, one item, and publishing-container status. GET-only, no i18n, no SDK.

Captions and alt text are Instagram user text and are returned wrapped as UntrustedText. Only the
opaque `after` cursor is ever surfaced; Meta-built paging URLs are never returned or followed.
"""

import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE, UntrustedText, untrusted
from feedhelm_mcp.services.paging import next_cursor, valid_cursor
from feedhelm_mcp.services.rawfields import flag_field, int_field, text_field, timestamp_field
from feedhelm_mcp.services.reader import GraphReader

MEDIA_PAGE_MAX: Final = 25
MEDIA_PAGE_DEFAULT: Final = 10
LIST_CAPTION_CHARS: Final = 300
CAPTION_MAX_CHARS: Final = 2200
ALT_TEXT_MAX_CHARS: Final = 1000

FACEBOOK_LOGIN_HOST: Final = "graph.facebook.com"
BASE_FIELDS: Final = (
    "id",
    "media_type",
    "permalink",
    "timestamp",
    "like_count",
    "comments_count",
    "thumbnail_url",
    "media_url",
    "is_comment_enabled",
    "is_ai_generated",
    "shortcode",
    "alt_text",
    "media_audio_type",
)
FACEBOOK_LOGIN_EXTRA: Final = ("caption", "media_product_type")
# Unverified: caption works on the Instagram Login host although Meta's page says Facebook Login
# only; media_product_type is left out there. The owner confirms both with one live read.
INSTAGRAM_LOGIN_EXTRA: Final = ("caption",)

CONTAINER_FIELDS: Final = "status_code,status"
STATUS_CODES: Final = frozenset({"EXPIRED", "ERROR", "FINISHED", "IN_PROGRESS", "PUBLISHED"})
_NUMBER: Final = re.compile(r"\d{4,}")

type StatusCode = Literal["EXPIRED", "ERROR", "FINISHED", "IN_PROGRESS", "PUBLISHED", "UNKNOWN"]


class MediaItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    media_type: str | None = None
    media_product_type: str | None = None
    permalink: str | None = None
    shortcode: str | None = None
    timestamp: datetime | None = None
    like_count: int | None = None
    comments_count: int | None = None
    is_comment_enabled: bool | None = None
    is_ai_generated: bool | None = None
    media_url: str | None = None
    thumbnail_url: str | None = None
    media_audio_type: str | None = None
    caption: UntrustedText | None = None
    caption_truncated: bool = False
    alt_text: UntrustedText | None = None


class MediaPage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    items: list[MediaItem]
    next_cursor: str | None = None
    untrusted_notice: str = UNTRUSTED_NOTICE


class MediaDetails(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    item: MediaItem
    untrusted_notice: str = UNTRUSTED_NOTICE


class ContainerStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    container_id: str
    status_code: StatusCode
    error_subcode: int | None = None


def media_fields(graph_host: str) -> str:
    extra = FACEBOOK_LOGIN_EXTRA if graph_host == FACEBOOK_LOGIN_HOST else INSTAGRAM_LOGIN_EXTRA
    return ",".join((*BASE_FIELDS, *extra))


def parse_media_item(raw: Mapping[str, Any], caption_chars: int) -> MediaItem:
    caption_raw = raw.get("caption")
    truncated = isinstance(caption_raw, str) and len(caption_raw) > caption_chars
    return MediaItem(
        id=str(raw.get("id", "")),
        media_type=text_field(raw, "media_type"),
        media_product_type=text_field(raw, "media_product_type"),
        permalink=text_field(raw, "permalink"),
        shortcode=text_field(raw, "shortcode"),
        timestamp=timestamp_field(raw),
        like_count=int_field(raw, "like_count"),
        comments_count=int_field(raw, "comments_count"),
        is_comment_enabled=flag_field(raw, "is_comment_enabled"),
        is_ai_generated=flag_field(raw, "is_ai_generated"),
        media_url=text_field(raw, "media_url"),
        thumbnail_url=text_field(raw, "thumbnail_url"),
        media_audio_type=text_field(raw, "media_audio_type"),
        caption=untrusted("caption", caption_raw, caption_chars),
        caption_truncated=truncated,
        alt_text=untrusted("alt_text", raw.get("alt_text"), ALT_TEXT_MAX_CHARS),
    )


def parse_page(body: Mapping[str, Any]) -> MediaPage:
    rows = body.get("data")
    items = (
        [parse_media_item(row, LIST_CAPTION_CHARS) for row in rows if isinstance(row, Mapping)]
        if isinstance(rows, list)
        else []
    )
    return MediaPage(items=items, next_cursor=next_cursor(body))


async def list_media(
    client: GraphReader, ig_user_id: str, graph_host: str, *, limit: int, after: str | None
) -> MediaPage:
    if not 1 <= limit <= MEDIA_PAGE_MAX:
        raise ValueError(f"limit must be between 1 and {MEDIA_PAGE_MAX}")
    params: dict[str, str | int] = {"fields": media_fields(graph_host), "limit": limit}
    if after is not None:
        if not valid_cursor(after):
            raise ValueError("cursor has an invalid format")
        params["after"] = after
    response = await client.get(ig_user_id, "media", params=params, account_key=ig_user_id)
    return parse_page(response.data)


async def get_media(client: GraphReader, ig_user_id: str, media_id: str, graph_host: str) -> MediaDetails:
    response = await client.get(media_id, params={"fields": media_fields(graph_host)}, account_key=ig_user_id)
    return MediaDetails(item=parse_media_item(response.data, CAPTION_MAX_CHARS))


async def get_container_status(client: GraphReader, container_id: str, account_key: str) -> ContainerStatus:
    response = await client.get(container_id, params={"fields": CONTAINER_FIELDS}, account_key=account_key)
    code = response.data.get("status_code")
    status_code: StatusCode = code if code in STATUS_CODES else "UNKNOWN"
    subcode: int | None = None
    if status_code == "ERROR":
        status = response.data.get("status")
        found = _NUMBER.search(status) if isinstance(status, str) else None
        subcode = int(found.group()) if found else None
    return ContainerStatus(container_id=container_id, status_code=status_code, error_subcode=subcode)
