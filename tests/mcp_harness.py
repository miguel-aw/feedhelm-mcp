"""In-process MCP client helpers. Tests may import the SDK; the import-boundary test scans src only."""

from typing import Any

from mcp import Client
from mcp.types import CallToolResult, TextContent, Tool


async def call_tool(server: Any, name: str, args: dict[str, Any] | None = None) -> CallToolResult:
    async with Client(server) as client:
        return await client.call_tool(name, args or {})


async def list_tools(server: Any) -> list[Tool]:
    async with Client(server) as client:
        return list((await client.list_tools()).tools)


def result_json(result: CallToolResult) -> str:
    """Structured content plus every text block, for canary and marker assertions."""
    parts = [str(result.structured_content)] if result.structured_content is not None else []
    parts.extend(block.text for block in result.content if isinstance(block, TextContent))
    return "\n".join(parts)
