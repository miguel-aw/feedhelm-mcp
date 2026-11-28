"""list_comments and list_comment_replies: read-only views of other people's comments."""

from typing import Annotated

from pydantic import Field

from feedhelm_mcp.services.comments import (
    COMMENT_PAGE_DEFAULT,
    COMMENT_PAGE_MAX,
    CommentPage,
)
from feedhelm_mcp.services.comments import list_comments as read_comments
from feedhelm_mcp.services.comments import list_replies as read_replies
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.inputs import Cursor, NumericId
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec

CommentPageSize = Annotated[int, Field(ge=1, le=COMMENT_PAGE_MAX, description="Comments per page")]

LIST_DESCRIPTION = describe(
    "Lists the top-level comments on one post, newest first, one page at a time (1 to 50, default 20). "
    "Pass next_cursor from a page as after to get the next one. Set include_replies to get the first "
    "replies inline. The text and usernames are written by other people.",
    untrusted=True,
)
REPLIES_DESCRIPTION = describe(
    "Lists the replies to one comment, one page at a time (1 to 50, default 20). Pass next_cursor "
    "from a page as after to get the next one. The text and usernames are written by other people.",
    untrusted=True,
)


def comments_specs(rt: ReadRuntime) -> list[ToolSpec]:
    async def list_comments(
        media_id: NumericId,
        limit: CommentPageSize = COMMENT_PAGE_DEFAULT,
        after: Cursor = None,
        include_replies: bool = False,
    ) -> CommentPage:
        client = rt.client()
        ig_user_id = rt.require_ig_user_id()
        return await read_comments(
            client, media_id, ig_user_id, limit=limit, after=after, include_replies=include_replies
        )

    async def list_comment_replies(
        comment_id: NumericId,
        limit: CommentPageSize = COMMENT_PAGE_DEFAULT,
        after: Cursor = None,
    ) -> CommentPage:
        client = rt.client()
        ig_user_id = rt.require_ig_user_id()
        return await read_replies(client, comment_id, ig_user_id, limit=limit, after=after)

    return [
        ToolSpec(
            name="list_comments",
            title=title("Comments on a post"),
            description=LIST_DESCRIPTION,
            fn=list_comments,
            untrusted_output=True,
            permission="instagram_manage_comments",
        ),
        ToolSpec(
            name="list_comment_replies",
            title=title("Replies to a comment"),
            description=REPLIES_DESCRIPTION,
            fn=list_comment_replies,
            untrusted_output=True,
            permission="instagram_manage_comments",
        ),
    ]
