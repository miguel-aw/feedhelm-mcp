"""list_conversations and read_conversation: experimental, read-only, registered only with `messages`.

DM bodies are private, so these tools exist only when the person turned the messages capability on.
Every text and username comes back as untrusted data; no id of another person is returned.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated, Final

from pydantic import Field

from feedhelm_mcp.graph.errors import GraphError
from feedhelm_mcp.services.messages import (
    CONVERSATION_PAGE_DEFAULT,
    CONVERSATION_PAGE_MAX,
    ConversationPage,
    DmThread,
    list_conversations,
    messaging_node,
    read_own_identity,
    read_thread,
)
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.inputs import ConversationId, Cursor
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec

ConversationPageSize = Annotated[
    int, Field(ge=1, le=CONVERSATION_PAGE_MAX, description="Conversations per page")
]

# Only the generic refusals are rewritten; specific hints (access switch, lock, rate limit) pass through.
_GENERIC_HINTS: Final = frozenset({"fix.permission_missing", "fix.invalid_request"})

_SHARED: Final = (
    "Messages are read only when the person asks, and only the latest 20 messages of a conversation "
    "can be read. The reply window is shown when one conversation is read. On apps without "
    "Advanced Access, Instagram may only show conversations with people who have a role on the app. "
    "Text and usernames are written by other people."
)
LIST_DESCRIPTION = describe(
    "Lists recent conversations, newest first, one page at a time (1 to 20, default 10), with the "
    "other person's username. Pass next_cursor from a page as after to get the next one. " + _SHARED,
    experimental=True,
    untrusted=True,
)
READ_DESCRIPTION = describe(
    "Reads the latest messages of one conversation (from list_conversations), newest first, and says "
    "for each whether the account sent it. It also shows the reply window as open, closed or unknown "
    "and when it closes. " + _SHARED,
    experimental=True,
    untrusted=True,
)


def _connection_problem(err: GraphError) -> ToolProblem:
    code = "unknown" if err.code is None else err.code
    subcode = "none" if err.subcode is None else err.subcode
    return ToolProblem("engage.dm_connection_check", code=code, subcode=subcode)


async def _translated[T](call: Callable[[], Awaitable[T]]) -> T:
    try:
        return await call()
    except GraphError as err:
        if err.hint_key in _GENERIC_HINTS:
            raise _connection_problem(err) from err
        raise


def messages_specs(rt: ReadRuntime) -> list[ToolSpec]:
    async def list_conversations_tool(
        limit: ConversationPageSize = CONVERSATION_PAGE_DEFAULT, after: Cursor = None
    ) -> ConversationPage:
        client = rt.client()
        ig = rt.require_ig_user_id()
        node = messaging_node(rt.settings.graph_host, ig)

        async def run() -> ConversationPage:
            own = await read_own_identity(client, ig)
            return await list_conversations(client, node, ig, own, limit=limit, after=after)

        return await _translated(run)

    async def read_conversation(conversation_id: ConversationId) -> DmThread:
        client = rt.client()
        ig = rt.require_ig_user_id()

        async def run() -> DmThread:
            own = await read_own_identity(client, ig)
            margin = rt.settings.dm_window_margin_seconds
            facts = await read_thread(client, conversation_id, ig, own, rt.now(), margin)
            return facts.thread

        return await _translated(run)

    return [
        ToolSpec(
            name="list_conversations",
            title=title("Recent conversations", experimental=True),
            description=LIST_DESCRIPTION,
            fn=list_conversations_tool,
            experimental=True,
            untrusted_output=True,
            permission="instagram_manage_messages",
            requires_capability="messages",
        ),
        ToolSpec(
            name="read_conversation",
            title=title("Messages in a conversation", experimental=True),
            description=READ_DESCRIPTION,
            fn=read_conversation,
            experimental=True,
            untrusted_output=True,
            permission="instagram_manage_messages",
            requires_capability="messages",
        ),
    ]
