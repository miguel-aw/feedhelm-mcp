"""Registry-wide proof of READ-08 and MCP-04: eleven read-only, correctly labelled, GET-only tools."""

from typing import Any

import pytest
import respx

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.descriptions import (
    EXPERIMENTAL,
    EXPERIMENTAL_TITLE,
    READ_ONLY,
    WRITE,
    label_problems,
)
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec
from tests.fakes.graph_fixtures import (
    account_insights_payload,
    comment_payload,
    comments_page_payload,
    container_payload,
    ig_account_payload,
    media_insights_payload,
    media_item_payload,
    media_page_payload,
    publishing_limit_payload,
    replies_payload,
)
from tests.mcp_harness import call_tool, list_tools, result_json

ALL_TOOLS = {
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
}
# list_comments and list_comment_replies were verified live on 2026-11-22/23 and lost the label;
# list_stories worked live on 2026-12-02 and lost it too.
DISCOVERY_TOOLS = {
    "list_tagged_media",
    "get_mention",
    "get_public_business_profile",
    "list_collaboration_invites",
    "list_collaborative_media",
}
EXPERIMENTAL_TOOLS = {"get_media_insights", "get_account_insights"} | DISCOVERY_TOOLS
UNTRUSTED_TOOLS = {
    "verify_account",
    "list_media",
    "get_media",
    "list_comments",
    "list_comment_replies",
    "list_audit_log",
    "list_stories",
} | DISCOVERY_TOOLS
LOCAL_TOOLS = {"server_status", "list_audit_log", "get_write_limits"}
IG = "/v27.0/1784000000"
MEDIA = "/v27.0/17900000001"
CAPTION = "CAPTION-FIXTURE-TEXT-ZZ"
COMMENT = "COMMENT-FIXTURE-TEXT-ZZ"

CALLS: list[tuple[str, dict[str, Any]]] = [
    ("server_status", {}),
    ("verify_account", {}),
    ("get_publishing_quota", {}),
    ("list_media", {}),
    ("get_media", {"media_id": "17900000001"}),
    ("get_container_status", {"container_id": "17910000001"}),
    ("get_media_insights", {"media_id": "17900000001"}),
    ("get_account_insights", {"demographics": "age"}),
    ("list_comments", {"media_id": "17900000001", "include_replies": True}),
    ("list_comment_replies", {"comment_id": "18000000001"}),
    ("list_tagged_media", {}),
    ("get_mention", {"kind": "caption", "mention_id": "17873440459141021"}),
    ("get_public_business_profile", {"username": "example_shop"}),
    ("list_collaboration_invites", {}),
    ("list_collaborative_media", {}),
    ("list_stories", {}),
    ("list_audit_log", {}),
    ("get_write_limits", {}),
]


@pytest.fixture
def specs(read_runtime: ReadRuntime) -> dict[str, ToolSpec]:
    return {s.name: s for s in build_read_specs(read_runtime, load_settings(), "0.1.0")}


def _server(read_runtime: ReadRuntime, redactor: Redactor) -> Any:
    return build_server(
        list(build_read_specs(read_runtime, load_settings(), "0.1.0")),
        redactor,
        version="0.1.0",
        lifespan=read_runtime.session,
        error_text=make_error_text(read_runtime.lang, read_runtime.settings.graph_host),
    )


def test_exact_tool_set(specs: dict[str, ToolSpec]) -> None:
    assert set(specs) == ALL_TOOLS
    assert len(specs) == 18


def test_default_listing_has_no_dm_tools(specs: dict[str, ToolSpec]) -> None:
    assert not {"list_conversations", "read_conversation"} & set(specs)


def test_messages_capability_adds_two(read_runtime: ReadRuntime) -> None:
    loaded = load_settings(overrides={"write_capabilities": ["messages"]})
    names = {s.name for s in build_read_specs(read_runtime, loaded, "0.1.0")}
    assert names == ALL_TOOLS | {"list_conversations", "read_conversation"}
    assert len(names) == 20


def test_labels_match_flags(specs: dict[str, ToolSpec]) -> None:
    for spec in specs.values():
        assert label_problems(spec) == [], spec.name


def test_flags_per_tool(specs: dict[str, ToolSpec]) -> None:
    for name, spec in specs.items():
        assert spec.read_only is True, name
        assert spec.destructive is False, name
        assert spec.idempotent is True, name
        assert spec.experimental is (name in EXPERIMENTAL_TOOLS), name
        assert spec.untrusted_output is (name in UNTRUSTED_TOOLS), name
        assert spec.open_world is (name not in LOCAL_TOOLS), name
        assert (spec.permission is None) is (name in LOCAL_TOOLS), name


def test_text_matches_flags(specs: dict[str, ToolSpec]) -> None:
    for name, spec in specs.items():
        assert spec.description.startswith(EXPERIMENTAL if spec.experimental else READ_ONLY), name
        assert READ_ONLY in spec.description, name
        assert WRITE not in spec.description, name
        assert (UNTRUSTED_NOTICE in spec.description) is spec.untrusted_output, name
        assert spec.title.startswith(EXPERIMENTAL_TITLE) is spec.experimental, name


async def test_wire_annotations(read_runtime: ReadRuntime, graph_redactor: Redactor) -> None:
    tools = await list_tools(_server(read_runtime, graph_redactor))
    assert {t.name for t in tools} == ALL_TOOLS
    for tool in tools:
        assert tool.annotations is not None, tool.name
        assert tool.annotations.read_only_hint is True, tool.name
        assert tool.annotations.destructive_hint is False, tool.name
        assert tool.annotations.idempotent_hint is True, tool.name
        if tool.name in EXPERIMENTAL_TOOLS:
            assert (tool.title or "").startswith("[EXPERIMENTAL]"), tool.name
            assert (tool.description or "").startswith(EXPERIMENTAL), tool.name


async def test_descriptions_never_carry_instagram_text(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    server = _server(read_runtime, graph_redactor)
    _mock_all_gets(fake_graph)
    for name, args in CALLS:
        await call_tool(server, name, args)
    for tool in await list_tools(server):
        text = f"{tool.title} {tool.description}"
        assert CAPTION not in text and COMMENT not in text


def _mock_all_gets(router: respx.MockRouter) -> None:
    router.get(IG).respond(200, json=ig_account_payload())
    router.get(f"{IG}/content_publishing_limit").respond(200, json=publishing_limit_payload(3))
    router.get(f"{IG}/media").respond(200, json=media_page_payload([media_item_payload(caption=CAPTION)]))
    router.get(MEDIA).respond(200, json=media_item_payload(caption=CAPTION))
    router.get("/v27.0/17910000001").respond(200, json=container_payload("FINISHED"))
    router.get(f"{MEDIA}/insights").respond(200, json=media_insights_payload({"reach": 1}))
    router.get(f"{IG}/insights").respond(200, json=account_insights_payload({"reach": 1}))
    router.get(f"{MEDIA}/comments").respond(200, json=comments_page_payload([comment_payload(text=COMMENT)]))
    router.get("/v27.0/18000000001/replies").respond(
        200, json=replies_payload([comment_payload(text=COMMENT)])
    )
    router.get(f"{IG}/tags").respond(200, json={"data": []})
    router.get(f"{IG}/stories").respond(200, json={"data": []})
    router.get(f"{IG}/collaboration_invites").respond(200, json={"data": []})
    router.get(f"{IG}/collaborative_media").respond(200, json={"data": []})


async def test_every_tool_sends_only_get(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    _mock_all_gets(fake_graph)
    writes = fake_graph.route(method__in=["POST", "DELETE", "PUT", "PATCH"]).respond(200, json={})
    server = _server(read_runtime, graph_redactor)
    for name, args in CALLS:
        result = await call_tool(server, name, args)
        assert not result.is_error, (name, result_json(result))
    assert writes.call_count == 0
    assert fake_graph.calls.call_count > 0
    assert {c.request.method for c in fake_graph.calls} == {"GET"}


async def test_default_registry_has_no_write_spec(specs: dict[str, ToolSpec]) -> None:
    assert all(spec.capability is None and spec.read_only for spec in specs.values())


async def test_server_status_reports_writes_disabled(
    read_runtime: ReadRuntime, graph_redactor: Redactor
) -> None:
    result = await call_tool(_server(read_runtime, graph_redactor), "server_status")
    assert result.structured_content is not None
    assert result.structured_content["writes_enabled"] is False
