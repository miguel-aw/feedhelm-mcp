"""Shared bounded input types: the model can only send values that pass these patterns."""

from typing import Annotated

from pydantic import Field

from feedhelm_mcp.engage.text import COMMENT_REPLY_MAX_CHARS, DM_TEXT_MAX_CHARS
from feedhelm_mcp.services.media import MEDIA_PAGE_MAX
from feedhelm_mcp.services.paging import CURSOR_PATTERN

# The schema engine has no \Z anchor; $ is equivalent here because the class excludes newlines.
_SCHEMA_CURSOR = CURSOR_PATTERN.pattern.replace(r"\Z", "$")

NumericId = Annotated[str, Field(pattern=r"^\d{1,32}$", description="Instagram id, numbers only")]
Cursor = Annotated[
    str | None,
    Field(
        default=None,
        pattern=_SCHEMA_CURSOR,
        description="Value of next_cursor from the previous page",
    ),
]
MediaPageSize = Annotated[int, Field(ge=1, le=MEDIA_PAGE_MAX, description="Posts per page")]

# Control parameters every write tool carries; the guard, not the tool, interprets them.
DryRun = Annotated[bool, Field(description="Preview only: show what would happen and change nothing")]
ConfirmToken = Annotated[
    str | None,
    Field(
        default=None,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]{1,64}$",
        description="One-time code the person got by running the approval command; only in confirm mode",
    ),
]
IdemKey = Annotated[
    str | None,
    Field(
        default=None,
        pattern=r"^[A-Za-z0-9_-]{8,64}$",
        description="Optional unique request code so a repeated call is not made twice",
    ),
]

ConversationId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=256,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Conversation id from list_conversations",
    ),
]
CommentText = Annotated[
    str, Field(min_length=1, max_length=COMMENT_REPLY_MAX_CHARS, description="Reply text")
]
DmText = Annotated[str, Field(min_length=1, max_length=DM_TEXT_MAX_CHARS, description="Message text")]
