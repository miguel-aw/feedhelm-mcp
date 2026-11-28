"""GET-only view of the Graph client.

Read services take this type so they can never post; the shared GraphClient
satisfies it structurally.
"""

from typing import Protocol

from feedhelm_mcp.graph.client import DEFAULT_ACCOUNT_KEY, GraphResponse, Params


class GraphReader(Protocol):
    async def get(
        self,
        *segments: str,
        params: Params | None = None,
        account_key: str = DEFAULT_ACCOUNT_KEY,
    ) -> GraphResponse: ...
