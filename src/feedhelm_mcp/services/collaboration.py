"""Pending collaboration invites: the list. GET-only, no i18n.

An invite is a post by another account that tagged this account as a collaborator; its id is the
post's media id. The owner username and the caption were written by another person, so both are
returned as UntrustedText. The media link Meta also sends is not requested into the output.
"""

from collections.abc import Mapping
from typing import Any, Final

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE, UntrustedText, untrusted
from feedhelm_mcp.services.foreign_media import page_params
from feedhelm_mcp.services.paging import after_cursor
from feedhelm_mcp.services.reader import GraphReader

INVITE_CAPTION_CHARS: Final = 600
USERNAME_MAX_CHARS: Final = 100


class CollaborationInvite(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    media_id: str
    owner_username: UntrustedText | None = None
    caption: UntrustedText | None = None


class InvitePage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    items: list[CollaborationInvite]
    next_cursor: str | None = None
    untrusted_notice: str = UNTRUSTED_NOTICE


def parse_invites(body: Mapping[str, Any]) -> InvitePage:
    rows = body.get("data")
    items = [
        CollaborationInvite(
            media_id=str(row.get("media_id", "")),
            owner_username=untrusted("username", row.get("media_owner_username"), USERNAME_MAX_CHARS),
            caption=untrusted("caption", row.get("caption"), INVITE_CAPTION_CHARS),
        )
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, Mapping)
    ]
    return InvitePage(items=items, next_cursor=after_cursor(body))


async def list_invites(client: GraphReader, ig_user_id: str, *, limit: int, after: str | None) -> InvitePage:
    """GET /{ig}/collaboration_invites (Meta allows 300 of these per account per day)."""
    params = page_params(None, limit, after)
    response = await client.get(ig_user_id, "collaboration_invites", params=params, account_key=ig_user_id)
    return parse_invites(response.data)
