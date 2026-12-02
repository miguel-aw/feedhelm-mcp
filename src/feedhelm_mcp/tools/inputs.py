"""Shared bounded input types: the model can only send values that pass these patterns."""

from typing import Annotated

from pydantic import Field

from feedhelm_mcp.engage.text import COMMENT_REPLY_MAX_CHARS, DM_TEXT_MAX_CHARS
from feedhelm_mcp.services.media import MEDIA_PAGE_MAX
from feedhelm_mcp.tools import shapes

# The schema only bounds the length; the strict shape is checked in feedhelm (tools/shapes.py) so a
# mistake gets one plain message instead of a raw validation error.
NumericId = Annotated[
    str,
    Field(max_length=shapes.SHORT_SCHEMA_MAX, description="Instagram id, numbers only"),
    shapes.ID,
]
Cursor = Annotated[
    str | None,
    Field(
        default=None,
        max_length=shapes.LONG_SCHEMA_MAX,
        description="Value of next_cursor from the previous page",
    ),
    shapes.CURSOR,
]
MediaPageSize = Annotated[int, Field(ge=1, le=MEDIA_PAGE_MAX, description="Posts per page")]

# Control parameters every write tool carries; the guard, not the tool, interprets them.
DryRun = Annotated[bool, Field(description="Preview only: show what would happen and change nothing")]
ConfirmToken = Annotated[
    str | None,
    Field(
        default=None,
        max_length=shapes.SHORT_SCHEMA_MAX,
        description="One-time code the person got by running the approval command; only in confirm mode",
    ),
    shapes.CONFIRM_TOKEN,
]
IdemKey = Annotated[
    str | None,
    Field(
        default=None,
        max_length=shapes.SHORT_SCHEMA_MAX,
        description="Optional unique request code so a repeated call is not made twice",
    ),
    shapes.IDEM_KEY,
]

ConversationId = Annotated[
    str,
    Field(
        max_length=2 * shapes.SHORT_SCHEMA_MAX,
        description="Conversation id from list_conversations",
    ),
    shapes.CONVERSATION_ID,
]
CommentText = Annotated[
    str, Field(min_length=1, max_length=COMMENT_REPLY_MAX_CHARS, description="Reply text")
]
DmText = Annotated[str, Field(min_length=1, max_length=DM_TEXT_MAX_CHARS, description="Message text")]
