"""Read-only collaboration views (invites, collaborative posts) and the own live Stories list."""

from feedhelm_mcp.services.collaboration import InvitePage, list_invites
from feedhelm_mcp.services.foreign_media import ForeignMediaPage
from feedhelm_mcp.services.foreign_media import list_collaborative_media as read_collaborative
from feedhelm_mcp.services.media import MediaPage
from feedhelm_mcp.services.stories import list_stories as read_stories
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.discovery_support import FOREIGN_PAGE_START, ForeignPageSize, require_facebook_login
from feedhelm_mcp.tools.inputs import Cursor
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec

INVITES_DESCRIPTION = describe(
    "Lists pending invitations from other accounts to be a collaborator on their post, one page at a "
    "time (1 to 25, default 10). The id of an invitation is the media_id of the post. Meta allows "
    "300 of these reads per account per day. Usernames and captions are written by other people.",
    experimental=True,
    untrusted=True,
)
COLLABORATIVE_DESCRIPTION = describe(
    "Lists posts by other accounts where your account is an accepted collaborator, one page at a time "
    "(1 to 25, default 10), with the combined like, comment and view counts Meta reports. Meta lists "
    "this for Facebook Login only. Captions and usernames are written by other people.",
    experimental=True,
    untrusted=True,
)
STORIES_DESCRIPTION = describe(
    "Lists your own Stories that are still live (Meta keeps them 24 hours). Use the ids with "
    "get_media_insights and product_type STORY. Captions are marked as untrusted text.",
    untrusted=True,
)


def collaboration_specs(rt: ReadRuntime) -> list[ToolSpec]:
    async def list_collaboration_invites(
        limit: ForeignPageSize = FOREIGN_PAGE_START, after: Cursor = None
    ) -> InvitePage:
        require_facebook_login(rt)
        return await list_invites(rt.client(), rt.require_ig_user_id(), limit=limit, after=after)

    async def list_collaborative_media(
        limit: ForeignPageSize = FOREIGN_PAGE_START, after: Cursor = None
    ) -> ForeignMediaPage:
        require_facebook_login(rt)
        return await read_collaborative(rt.client(), rt.require_ig_user_id(), limit=limit, after=after)

    async def list_stories() -> MediaPage:
        return await read_stories(rt.client(), rt.require_ig_user_id())

    return [
        ToolSpec(
            name="list_collaboration_invites",
            title=title("Collaboration invitations", experimental=True),
            description=INVITES_DESCRIPTION,
            fn=list_collaboration_invites,
            experimental=True,
            untrusted_output=True,
            permission="instagram_basic",
        ),
        ToolSpec(
            name="list_collaborative_media",
            title=title("Posts you collaborate on", experimental=True),
            description=COLLABORATIVE_DESCRIPTION,
            fn=list_collaborative_media,
            experimental=True,
            untrusted_output=True,
            permission="instagram_basic",
        ),
        ToolSpec(
            name="list_stories",
            title=title("Your live Stories"),
            description=STORIES_DESCRIPTION,
            fn=list_stories,
            untrusted_output=True,
            permission="instagram_basic",
        ),
    ]
