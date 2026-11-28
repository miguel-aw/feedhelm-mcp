"""Factory for the shared async HTTP client used by the Graph client.

No token, no query params: authentication is a header added by the Graph client
The caller owns the lifecycle (`async with build_async_client(...)`).
"""

import httpx

from feedhelm_mcp import __version__
from feedhelm_mcp.config.settings import Settings

USER_AGENT = f"feedhelm/{__version__}"


def build_async_client(
    settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=f"https://{settings.graph_host}/{settings.graph_version}/",
        timeout=httpx.Timeout(settings.http_timeout_seconds),
        headers={"User-Agent": USER_AGENT},
        follow_redirects=False,
        transport=transport,
    )
