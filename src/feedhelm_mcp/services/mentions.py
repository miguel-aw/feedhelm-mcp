"""One mention, looked up by id. GET-only, no i18n.

Meta has no list endpoint for mentions: a comment or a caption that @mentions the account can only be
read by its id (the id comes from a webhook notification or from the person). The id is digits only
and is the only thing placed in the request, so nothing a stranger wrote can reach it.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE, UntrustedText, untrusted
from feedhelm_mcp.services.rawfields import int_field, text_field, timestamp_field
from feedhelm_mcp.services.reader import GraphReader

MENTION_TEXT_CHARS: Final = 2200
USERNAME_MAX_CHARS: Final = 100

COMMENT_FIELDS: Final = "id,text,timestamp,like_count,media{id,permalink}"
MEDIA_FIELDS: Final = "id,caption,media_type,timestamp,username,like_count,comments_count"

type MentionKind = Literal["comment", "caption"]


class Mention(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: MentionKind
    id: str
    timestamp: datetime | None = None
    like_count: int | None = None
    comments_count: int | None = None
    media_type: str | None = None
    media_id: str | None = None
    permalink: str | None = None
    text: UntrustedText | None = None
    username: UntrustedText | None = None
    untrusted_notice: str = UNTRUSTED_NOTICE


def _inner(body: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = body.get(key)
    return value if isinstance(value, Mapping) else {}


def parse_comment_mention(body: Mapping[str, Any]) -> Mention:
    raw = _inner(body, "mentioned_comment")
    media = _inner(raw, "media")
    return Mention(
        kind="comment",
        id=str(raw.get("id", "")),
        timestamp=timestamp_field(raw),
        like_count=int_field(raw, "like_count"),
        media_id=text_field(media, "id"),
        permalink=text_field(media, "permalink"),
        text=untrusted("comment", raw.get("text"), MENTION_TEXT_CHARS),
    )


def parse_caption_mention(body: Mapping[str, Any]) -> Mention:
    raw = _inner(body, "mentioned_media")
    return Mention(
        kind="caption",
        id=str(raw.get("id", "")),
        timestamp=timestamp_field(raw),
        like_count=int_field(raw, "like_count"),
        comments_count=int_field(raw, "comments_count"),
        media_type=text_field(raw, "media_type"),
        text=untrusted("caption", raw.get("caption"), MENTION_TEXT_CHARS),
        username=untrusted("username", raw.get("username"), USERNAME_MAX_CHARS),
    )


async def read_mention(client: GraphReader, ig_user_id: str, kind: MentionKind, target_id: str) -> Mention:
    """`target_id` must already be a digits-only id (the tool input pattern enforces it)."""
    if not target_id.isdecimal() or not target_id.isascii():
        raise ValueError("mention id must be digits only")
    if kind == "comment":
        fields = f"mentioned_comment.comment_id({target_id}){{{COMMENT_FIELDS}}}"
    else:
        fields = f"mentioned_media.media_id({target_id}){{{MEDIA_FIELDS}}}"
    response = await client.get(ig_user_id, params={"fields": fields}, account_key=ig_user_id)
    return parse_comment_mention(response.data) if kind == "comment" else parse_caption_mention(response.data)
