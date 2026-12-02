"""Read tools: a known-missing permission stops the call before Meta; unknown or stale scopes do not."""

from datetime import UTC, datetime
from typing import Any

import pytest
import respx

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.context import build_safety_context
from feedhelm_mcp.safety.permissions import TOOL_REQUIREMENTS, missing_for_tool, required_permissions
from feedhelm_mcp.safety.scope_cache import MAX_AGE_SECONDS, write_scope_cache
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.clock import FakeWallClock
from tests.fakes.discovery_payloads import profile_payload
from tests.mcp_harness import call_tool, result_json

FB = "graph.facebook.com"
IG_PATH = "/v27.0/1784000000"
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
BASIC_ONLY = ["instagram_basic", "pages_show_list"]
WITH_INSIGHTS = [*BASIC_ONLY, "instagram_manage_insights"]


def _rig(rt: ReadRuntime, redactor: Redactor, scopes: list[str] | None, *, age: float = 60.0) -> Any:
    safety = build_safety_context(rt.settings, redactor, FakeWallClock(NOW))
    if scopes is not None:
        write_scope_cache(safety.state_dir, scopes, NOW.timestamp() - age)
    specs = build_read_specs(rt, load_settings(), "0.3.0", safety=safety)
    return build_server(
        specs,
        redactor,
        version="0.3.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


async def _profile(server: Any) -> Any:
    return await call_tool(server, "get_public_business_profile", {"username": "example_shop"})


async def test_known_missing_permission_stops_before_any_call(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    result = await _profile(_rig(read_runtime, graph_redactor, BASIC_ONLY))
    assert result.is_error
    assert t("tool.perm.missing", "en", permission="instagram_manage_insights") in result_json(result)
    assert fake_graph.calls.call_count == 0


async def test_present_permission_lets_the_call_through(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(IG_PATH).respond(200, json=profile_payload())
    result = await _profile(_rig(read_runtime, graph_redactor, WITH_INSIGHTS))
    assert not result.is_error and route.called


@pytest.mark.parametrize("scopes", [None])
async def test_unknown_scopes_call_as_before(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, scopes: None
) -> None:
    route = fake_graph.get(IG_PATH).respond(200, json=profile_payload())
    result = await _profile(_rig(read_runtime, graph_redactor, scopes))
    assert not result.is_error and route.called


async def test_a_stale_cache_counts_as_unknown(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(IG_PATH).respond(200, json=profile_payload())
    server = _rig(read_runtime, graph_redactor, BASIC_ONLY, age=MAX_AGE_SECONDS + 5)
    result = await _profile(server)
    assert not result.is_error and route.called


async def test_message_is_plain_in_portuguese_too(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    rt = read_runtime
    rt._lang = "pt-BR"  # the runtime reads its language once at build time
    result = await _profile(_rig(rt, graph_redactor, BASIC_ONLY))
    assert result.is_error
    assert "instagram_manage_insights" in result_json(result) and "nada foi enviado" in result_json(result)
    assert fake_graph.calls.call_count == 0


async def test_a_token_from_the_other_login_style_is_not_wrongly_refused(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(IG_PATH).respond(200, json=profile_payload())
    scopes = ["instagram_business_basic", "instagram_business_manage_insights"]
    result = await _profile(_rig(read_runtime, graph_redactor, scopes))
    assert not result.is_error and route.called


def test_business_discovery_needs_insights_and_basic() -> None:
    assert required_permissions("get_public_business_profile", FB) == [
        "instagram_manage_insights",
        "instagram_basic",
    ]
    assert missing_for_tool("get_public_business_profile", FB, frozenset({"instagram_basic"})) == (
        "instagram_manage_insights"
    )
    assert missing_for_tool("get_public_business_profile", FB, frozenset({"instagram_manage_insights"})) == (
        "instagram_basic"
    )


def test_every_read_tool_with_a_permission_is_mapped_and_agrees_with_its_spec(
    read_runtime: ReadRuntime,
) -> None:
    specs = build_read_specs(read_runtime, load_settings(), "0.3.0")
    for spec in specs:
        if spec.permission is None or spec.name == "verify_account":  # verify is the diagnostic itself
            continue
        assert spec.name in TOOL_REQUIREMENTS, spec.name
        assert required_permissions(spec.name, FB)[0] == spec.permission, spec.name
