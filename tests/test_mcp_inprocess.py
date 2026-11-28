"""The adapter driven by a real in-process MCP client. Canaries are built at runtime."""

import logging
from typing import Any

import pytest
from mcp import Client
from pydantic import BaseModel

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.mcp_server import RedactMiddleware, build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.status import status_specs


class Echo(BaseModel):
    note: str


def _redactor(canary: str) -> Redactor:
    redactor = Redactor()
    redactor.register(canary)
    return redactor


def _specs(canary: str) -> list[ToolSpec]:
    async def boom() -> Echo:
        raise ValueError(f"upstream said {canary}")

    async def leak() -> Echo:
        return Echo(note=f"value {canary} here")

    return [
        *status_specs(load_settings(), token_source="env", version="0.1.0"),
        ToolSpec(name="boom", title="Boom", description="Read-only. test", fn=boom),
        ToolSpec(name="leak", title="Leak", description="Read-only. test", fn=leak),
    ]


@pytest.fixture
def server_for(canary: str) -> Any:
    return build_server(_specs(canary), _redactor(canary), version="0.1.0")


async def test_lists_server_status_with_annotations_and_schema(server_for: Any) -> None:
    async with Client(server_for) as client:
        tools = (await client.list_tools()).tools
    tool = next(t for t in tools if t.name == "server_status")
    ann = tool.annotations
    assert ann is not None
    assert (ann.read_only_hint, ann.destructive_hint, ann.idempotent_hint, ann.open_world_hint) == (
        True,
        False,
        True,
        False,
    )
    wire = tool.model_dump(by_alias=True, exclude_none=True)
    assert wire["annotations"]["readOnlyHint"] is True
    assert "verbose" in wire["inputSchema"]["properties"]  # settles assumption A6


async def test_calls_server_status(server_for: Any) -> None:
    async with Client(server_for) as client:
        result = await client.call_tool("server_status", {})
    assert not result.is_error
    assert result.structured_content is not None
    assert result.structured_content["token_configured"] is True
    assert result.structured_content["token_source"] == "env"


async def test_exception_text_is_scrubbed(server_for: Any, canary: str) -> None:
    async with Client(server_for) as client:
        result = await client.call_tool("boom", {})
    text = result.model_dump_json()
    assert result.is_error
    assert "ValueError" in text
    assert "[REDACTED]" in text
    assert canary not in text


async def test_result_fields_are_scrubbed(server_for: Any, canary: str) -> None:
    async with Client(server_for) as client:
        result = await client.call_tool("leak", {})
    text = result.model_dump_json()
    assert not result.is_error
    assert "[REDACTED]" in text
    assert canary not in text
    assert result.structured_content is not None
    assert canary not in str(result.structured_content)


async def test_validation_echo_is_scrubbed(server_for: Any, canary: str) -> None:
    async with Client(server_for) as client:
        try:
            result = await client.call_tool("server_status", {"verbose": canary})
            text = result.model_dump_json()
        except Exception as exc:  # the SDK may raise instead of returning an error result
            text = repr(exc) + str(exc)
    assert canary not in text


async def test_middleware_passes_through_on_internal_failure(
    canary: str, caplog: pytest.LogCaptureFixture
) -> None:
    class Exploding(Redactor):
        def scrub_obj(self, obj: object) -> object:
            raise RuntimeError(f"internal {canary}")

    middleware = RedactMiddleware(Exploding())
    sentinel = Echo(note="ok")

    async def call_next(_ctx: object) -> Echo:
        return sentinel

    with caplog.at_level(logging.WARNING):
        out = await middleware(None, call_next)  # type: ignore[arg-type]
    assert out is sentinel
    assert "redaction middleware pass-through" in caplog.text
    assert canary not in caplog.text
