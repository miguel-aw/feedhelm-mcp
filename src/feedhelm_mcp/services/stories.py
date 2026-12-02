"""Own live Stories (GET /{ig}/stories). GET-only, no i18n.

Meta lists a Story for 24 hours and documents no paging for this edge. The ids feed
get_media_insights (Story metrics). Captions are the person's own text but still marked untrusted,
like every caption this server returns.
"""

from typing import Final

from feedhelm_mcp.services.media import MediaPage, parse_page
from feedhelm_mcp.services.reader import GraphReader

STORY_FIELDS: Final = "id,media_type,media_product_type,permalink,timestamp,caption"


async def list_stories(client: GraphReader, ig_user_id: str) -> MediaPage:
    response = await client.get(
        ig_user_id, "stories", params={"fields": STORY_FIELDS}, account_key=ig_user_id
    )
    return parse_page(response.data)
