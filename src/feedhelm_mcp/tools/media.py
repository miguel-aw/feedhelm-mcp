"""list_media, get_media and get_container_status: read-only views of posts and containers."""

from feedhelm_mcp.services.media import (
    MEDIA_PAGE_DEFAULT,
    ContainerStatus,
    MediaDetails,
    MediaPage,
)
from feedhelm_mcp.services.media import get_container_status as read_container_status
from feedhelm_mcp.services.media import get_media as read_media
from feedhelm_mcp.services.media import list_media as read_media_page
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.inputs import Cursor, MediaPageSize, NumericId
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec

LIST_DESCRIPTION = describe(
    "Lists the account's recent posts, newest first, one page at a time (1 to 25, default 10). "
    "Pass next_cursor from a page as after to get the next one. Stories are not included and Meta "
    "returns at most the 10,000 most recent posts. Captions are cut to 300 characters here. "
    "media_url is a temporary signed link that expires; do not store it, ask again when needed.",
    untrusted=True,
)
GET_DESCRIPTION = describe(
    "Shows one post with its full caption and whether Meta labels it as AI-generated "
    "(true, false, or not reported). "
    "media_url is a temporary signed link that expires; do not store it, ask again when needed.",
    untrusted=True,
)
CONTAINER_DESCRIPTION = describe(
    "Shows the status of a publishing container: EXPIRED, ERROR, FINISHED, IN_PROGRESS, PUBLISHED or "
    "UNKNOWN. A container expires 24 hours after creation if it is not published."
)


def media_specs(rt: ReadRuntime) -> list[ToolSpec]:
    async def list_media(limit: MediaPageSize = MEDIA_PAGE_DEFAULT, after: Cursor = None) -> MediaPage:
        client = rt.client()
        ig_user_id = rt.require_ig_user_id()
        return await read_media_page(client, ig_user_id, rt.settings.graph_host, limit=limit, after=after)

    async def get_media(media_id: NumericId) -> MediaDetails:
        client = rt.client()
        ig_user_id = rt.require_ig_user_id()
        return await read_media(client, ig_user_id, media_id, rt.settings.graph_host)

    async def get_container_status(container_id: NumericId) -> ContainerStatus:
        client = rt.client()
        ig_user_id = rt.require_ig_user_id()
        return await read_container_status(client, container_id, ig_user_id)

    return [
        ToolSpec(
            name="list_media",
            title=title("List recent posts"),
            description=LIST_DESCRIPTION,
            fn=list_media,
            untrusted_output=True,
            permission="instagram_basic",
        ),
        ToolSpec(
            name="get_media",
            title=title("Post details"),
            description=GET_DESCRIPTION,
            fn=get_media,
            untrusted_output=True,
            permission="instagram_basic",
        ),
        ToolSpec(
            name="get_container_status",
            title=title("Publishing container status"),
            description=CONTAINER_DESCRIPTION,
            fn=get_container_status,
            permission="instagram_content_publish",
        ),
    ]
