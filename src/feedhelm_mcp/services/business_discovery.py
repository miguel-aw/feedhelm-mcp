"""Public data of one other professional account, through Meta's business_discovery field.

GET-only, no i18n. One username per call. The username must match a strict shape before it is placed
in the request, because it is written inside the `fields` expression. Every text value (name, bio,
website, caption) was written by someone else, so it is returned as UntrustedText; links are shown as
text and never followed. Meta documents cursors without a `next` link for the media list.
"""

import re
from collections.abc import Mapping
from typing import Any, Final

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE, UntrustedText, untrusted
from feedhelm_mcp.services.foreign_media import ForeignMedia, parse_media_rows
from feedhelm_mcp.services.paging import after_cursor, valid_cursor
from feedhelm_mcp.services.rawfields import int_field
from feedhelm_mcp.services.reader import GraphReader

# Instagram usernames: letters, digits, dot and underscore, at most 30 characters.
USERNAME_PATTERN: Final = re.compile(r"^[A-Za-z0-9._]{1,30}\Z")
MEDIA_LIMIT_MAX: Final = 25
MEDIA_LIMIT_DEFAULT: Final = 5
BIO_MAX_CHARS: Final = 500
WEBSITE_MAX_CHARS: Final = 300
NAME_MAX_CHARS: Final = 150

PROFILE_FIELDS: Final = "id,username,name,biography,website,followers_count,follows_count,media_count"
MEDIA_FIELDS: Final = (
    "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count,view_count"
)


class PublicProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str | None = None
    followers_count: int | None = None
    follows_count: int | None = None
    media_count: int | None = None
    username: UntrustedText | None = None
    name: UntrustedText | None = None
    biography: UntrustedText | None = None
    website: UntrustedText | None = None
    media: list[ForeignMedia] | None = None
    next_cursor: str | None = None
    untrusted_notice: str = UNTRUSTED_NOTICE


def valid_username(value: str) -> bool:
    return USERNAME_PATTERN.match(value) is not None


def discovery_fields(username: str, media_limit: int, after: str | None) -> str:
    if not valid_username(username):
        raise ValueError("username has an invalid shape")
    if not 0 <= media_limit <= MEDIA_LIMIT_MAX:
        raise ValueError(f"media_limit must be between 0 and {MEDIA_LIMIT_MAX}")
    inner = PROFILE_FIELDS
    if media_limit > 0:
        cursor = ""
        if after is not None:
            if not valid_cursor(after):
                raise ValueError("cursor has an invalid format")
            cursor = f".after({after})"
        inner += f",media.limit({media_limit}){cursor}{{{MEDIA_FIELDS}}}"
    return f"business_discovery.username({username}){{{inner}}}"


def parse_profile(body: Mapping[str, Any]) -> PublicProfile:
    raw = body.get("business_discovery")
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    media_block = data.get("media")
    media: list[ForeignMedia] | None = None
    cursor: str | None = None
    if isinstance(media_block, Mapping):
        media = parse_media_rows(media_block)
        cursor = after_cursor(media_block)
    ident = data.get("id")
    return PublicProfile(
        id=ident if isinstance(ident, str) else None,
        followers_count=int_field(data, "followers_count"),
        follows_count=int_field(data, "follows_count"),
        media_count=int_field(data, "media_count"),
        username=untrusted("username", data.get("username"), NAME_MAX_CHARS),
        name=untrusted("username", data.get("name"), NAME_MAX_CHARS),
        biography=untrusted("bio", data.get("biography"), BIO_MAX_CHARS),
        website=untrusted("bio", data.get("website"), WEBSITE_MAX_CHARS),
        media=media,
        next_cursor=cursor,
    )


async def read_public_profile(
    client: GraphReader, ig_user_id: str, username: str, *, media_limit: int, after: str | None
) -> PublicProfile:
    fields = discovery_fields(username, media_limit, after)
    response = await client.get(ig_user_id, params={"fields": fields}, account_key=ig_user_id)
    return parse_profile(response.data)
