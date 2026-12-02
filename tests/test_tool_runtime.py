"""One shared Graph client per server process, local failures before any HTTP, enforced labels."""

import contextlib
from collections.abc import AsyncIterator
from typing import Any

import pytest
import respx
from mcp import Client
from pydantic import BaseModel

from feedhelm_mcp.config.settings import Settings, load_settings
from feedhelm_mcp.graph.errors import ErrorKind, GraphError, GraphUsageError
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.descriptions import describe
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec
from tests.fakes.clock import FakeClock
from tests.mcp_harness import call_tool, list_tools

PATH = "/v27.0/1784000000"


class Probe(BaseModel):
    ok: bool = True


def _probe_spec(rt: ReadRuntime, seen: list[object]) -> ToolSpec:
    async def probe() -> Probe:
        client = rt.client()
        seen.append(client)
        await client.get("1784000000", params={"fields": "id"})
        return Probe()

    return ToolSpec(name="probe", title="Probe", description=describe("Test probe."), fn=probe)


def test_build_server_without_lifespan_still_works(canary: str) -> None:
    server = build_server([], Redactor(), version="0.1.0")
    assert server is not None


async def test_lifespan_entered_once_per_session(canary: str) -> None:
    events: list[str] = []

    @contextlib.asynccontextmanager
    async def lifespan() -> AsyncIterator[None]:
        events.append("enter")
        try:
            yield
        finally:
            events.append("exit")

    server = build_server([], Redactor(), version="0.1.0", lifespan=lifespan)
    await list_tools(server)
    assert events == ["enter", "exit"]


async def test_three_calls_share_one_client_and_pacer(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, fake_clock: FakeClock
) -> None:
    fake_graph.get(PATH).respond(200, json={"id": "1784000000"})
    seen: list[object] = []
    server = build_server(
        [_probe_spec(read_runtime, seen)],
        Redactor(),
        version="0.1.0",
        lifespan=read_runtime.session,
    )
    async with Client(server) as client:
        for _ in range(3):
            result = await client.call_tool("probe", {})
            assert not result.is_error
    assert len(seen) == 3
    assert seen[0] is seen[1] is seen[2]
    assert fake_clock.sleeps == [1.0, 1.0]


async def test_no_token_fails_locally_with_zero_http(
    read_runtime_no_token: ReadRuntime, fake_graph: respx.MockRouter
) -> None:
    async with read_runtime_no_token.session():
        with pytest.raises(GraphError) as info:
            read_runtime_no_token.client()
    assert info.value.kind is ErrorKind.TOKEN_MISSING
    assert info.value.local is True
    assert len(fake_graph.calls) == 0


async def test_client_outside_session_is_usage_error(read_runtime: ReadRuntime) -> None:
    with pytest.raises(GraphUsageError):
        read_runtime.client()


async def test_client_cleared_after_session(read_runtime: ReadRuntime) -> None:
    async with read_runtime.session():
        read_runtime.client()
    with pytest.raises(GraphUsageError):
        read_runtime.client()


def test_require_ig_user_id(read_runtime: ReadRuntime) -> None:
    assert read_runtime.require_ig_user_id() == "1784000000"


def test_require_ig_user_id_missing(graph_redactor: Redactor) -> None:
    rt = ReadRuntime(Settings(), None, graph_redactor, "en", token_source=None)
    with pytest.raises(ToolProblem) as info:
        rt.require_ig_user_id()
    assert info.value.key == "tool.missing_ig_user_id"


def test_tool_problem_str_has_key_not_field_values() -> None:
    problem = ToolProblem("tool.x", name="SECRET-USER-TEXT", count=3)
    assert "tool.x" in str(problem)
    assert "SECRET-USER-TEXT" not in str(problem)
    assert problem.fields == {"name": "SECRET-USER-TEXT", "count": 3}


def test_runtime_properties(read_runtime: ReadRuntime) -> None:
    assert read_runtime.lang == "en"
    assert read_runtime.token_source == "env"
    assert read_runtime.token_configured is True
    assert read_runtime.now().tzinfo is not None


def test_registry_includes_status(read_runtime: ReadRuntime) -> None:
    specs = build_read_specs(read_runtime, load_settings(), "0.1.0")
    assert "server_status" in [s.name for s in specs]


def test_registry_refuses_mislabelled_tool(read_runtime: ReadRuntime) -> None:
    async def bad() -> Probe:
        return Probe()

    bad_spec = ToolSpec(name="bad_tool", title="Bad", description="Lists things.", fn=bad)
    with pytest.raises(ValueError, match="bad_tool"):
        build_read_specs(read_runtime, load_settings(), "0.1.0", extra=[bad_spec])


async def test_harness_lists_registered_tools(read_runtime: ReadRuntime) -> None:
    specs = build_read_specs(read_runtime, load_settings(), "0.1.0")
    server: Any = build_server(specs, Redactor(), "0.1.0", lifespan=read_runtime.session)
    assert [t.name for t in await list_tools(server)] == [
        "server_status",
        "verify_account",
        "get_publishing_quota",
        "list_media",
        "get_media",
        "get_container_status",
        "get_media_insights",
        "get_account_insights",
        "list_comments",
        "list_comment_replies",
        "list_tagged_media",
        "get_mention",
        "get_public_business_profile",
        "list_collaboration_invites",
        "list_collaborative_media",
        "list_stories",
        "list_audit_log",
        "get_write_limits",
    ]
    result = await call_tool(server, "server_status", {})
    assert not result.is_error
