"""SDK-free tool description. mcp_server.py turns it into a registered SDK tool."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import BaseModel

from feedhelm_mcp.config.capabilities import WriteCapability


@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str
    description: str
    fn: Callable[..., Awaitable[BaseModel]]
    read_only: bool = True
    destructive: bool = False
    idempotent: bool = True
    open_world: bool = True
    experimental: bool = False
    untrusted_output: bool = False
    permission: str | None = None  # Facebook Login permission the Meta call needs; None for local tools
    capability: WriteCapability | None = None  # required for write tools, forbidden for read tools
    requires_capability: WriteCapability | None = None  # read tools only: listed when this capability is on
