"""list_comments and list_comment_replies through the in-process MCP client and a fake Graph."""

import json
from typing import Any

import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.comments import comments_specs
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, READ_ONLY
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.graph_fixtures import (
    comment_payload,
    comments_page_payload,
    error_body,
    hostile_texts,
    replies_payload,
)
from tests.mcp_harness import call_tool, list_tools, result_json

COMMENTS = "/v27.0/17900000001/comments"
REPLIES = "/v27.0/18000000001/replies"
NAMES = ("list_comments", "list_comment_replies")


def _server(rt: ReadRuntime, redactor: Redactor) -> Any:
    return build_server(
        comments_specs(rt),
        redactor,
        version="0.1.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


def _data(result: Any) -> dict[str, Any]:
    assert result.structured_content is not None
    return dict(result.structured_content)


async def test_labels_and_annotations(read_runtime: ReadRuntime, graph_redactor: Redactor) -> None:
    tools = {tool.name: tool for tool in await list_tools(_server(read_runtime, graph_redactor))}
    assert set(tools) == set(NAMES)
    for name in NAMES:
        tool = tools[name]
        assert "[EXPERIMENTAL]" not in (tool.title or "")  # verified live 2026-11-22/23
        description = tool.description or ""
        assert not description.startswith(EXPERIMENTAL)
        assert description.startswith(READ_ONLY)
        assert READ_ONLY in description
        assert UNTRUSTED_NOTICE in description
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


async def test_schemas(read_runtime: ReadRuntime, graph_redactor: Redactor) -> None:
    tools = {tool.name: tool for tool in await list_tools(_server(read_runtime, graph_redactor))}
    for name, arg in (("list_comments", "media_id"), ("list_comment_replies", "comment_id")):
        schema = tools[name].input_schema
        props = schema["properties"]
        assert arg in schema["required"]
        assert "pattern" not in props[arg] and props[arg]["maxLength"] == 256
        assert props["limit"]["minimum"] == 1
        assert props["limit"]["maximum"] == 50
        assert props["limit"]["default"] == 20
        assert "maxLength" in str(props["after"])
    flag = tools["list_comments"].input_schema["properties"]["include_replies"]
    assert flag["type"] == "boolean"
    assert flag["default"] is False
    assert "include_replies" not in tools["list_comment_replies"].input_schema["properties"]


async def test_spec_flags(read_runtime: ReadRuntime) -> None:
    for spec in comments_specs(read_runtime):
        assert spec.experimental is False
        assert spec.untrusted_output is True
        assert spec.read_only is True
        assert spec.permission == "instagram_manage_comments"


async def test_comments_untrusted_in_both_channels(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(COMMENTS).respond(200, json=comments_page_payload([comment_payload()]))
    result = await call_tool(
        _server(read_runtime, graph_redactor), "list_comments", {"media_id": "17900000001"}
    )
    expected = {"untrusted": True, "origin": "comment", "text": "What a lovely example comment"}
    assert _data(result)["items"][0]["text"] == expected
    block = json.loads(result.content[0].text)  # type: ignore[union-attr]
    assert block["items"][0]["text"] == expected
    assert block["items"][0]["username"]["origin"] == "username"
    assert block["untrusted_notice"] == UNTRUSTED_NOTICE


async def test_canary_in_comment_redacted(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    texts = hostile_texts(meta_like_canary)
    fake_graph.get(COMMENTS).respond(
        200,
        json=comments_page_payload(
            [comment_payload(id=str(18000000100 + i), text=x) for i, x in enumerate(texts)]
        ),
    )
    result = await call_tool(
        _server(read_runtime, graph_redactor), "list_comments", {"media_id": "17900000001"}
    )
    out = result_json(result)
    assert meta_like_canary not in out
    assert "[REDACTED]" in out
    assert chr(0x202E) not in out


async def test_page_two_sends_cursor(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(COMMENTS).respond(
        200, json=comments_page_payload([comment_payload()], after="CUR1", has_next=True)
    )
    server = _server(read_runtime, graph_redactor)
    first = _data(await call_tool(server, "list_comments", {"media_id": "17900000001"}))
    assert first["next_cursor"] == "CUR1"
    await call_tool(server, "list_comments", {"media_id": "17900000001", "after": first["next_cursor"]})
    assert route.calls[1].request.url.params["after"] == "CUR1"
    assert "after" not in route.calls[0].request.url.params


async def test_include_replies_flag_reaches_fields(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(COMMENTS).respond(200, json=comments_page_payload([]))
    await call_tool(
        _server(read_runtime, graph_redactor),
        "list_comments",
        {"media_id": "17900000001", "include_replies": True},
    )
    assert "replies{" in route.calls[0].request.url.params["fields"]


async def test_replies_tool(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(REPLIES).respond(200, json=replies_payload([comment_payload(id="18000000002", text="hi")]))
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor), "list_comment_replies", {"comment_id": "18000000001"}
        )
    )
    assert data["items"][0]["text"]["untrusted"] is True
    assert data["items"][0]["id"] == "18000000002"


async def test_permission_error_names_permission_per_host(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    fake_graph.get(COMMENTS).respond(403, json=error_body(10))
    result = await call_tool(
        _server(read_runtime, graph_redactor), "list_comments", {"media_id": "17900000001"}
    )
    assert result.is_error
    assert "instagram_manage_comments" in result_json(result)

    graph_redactor.register(meta_like_canary)
    rt = ReadRuntime(
        Settings(ig_user_id="1784000000", graph_host="graph.instagram.com"),
        SecretStr(meta_like_canary),
        graph_redactor,
        "en",
        token_source="env",
    )
    with respx.mock(base_url="https://graph.instagram.com", assert_all_mocked=True) as router:
        router.get("/v27.0/17900000001/comments").respond(403, json=error_body(10))
        result2 = await call_tool(_server(rt, graph_redactor), "list_comments", {"media_id": "17900000001"})
    assert result2.is_error
    assert "instagram_business_manage_comments" in result_json(result2)


async def test_bad_inputs_zero_http(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    server = _server(read_runtime, graph_redactor)
    assert (await call_tool(server, "list_comments", {"media_id": "abc"})).is_error
    assert (await call_tool(server, "list_comments", {"media_id": "17900000001", "limit": 51})).is_error
    assert (await call_tool(server, "list_comment_replies", {"comment_id": "1;2"})).is_error
    assert (await call_tool(server, "list_comment_replies", {"comment_id": "1", "limit": 0})).is_error
    assert len(fake_graph.calls) == 0


async def test_missing_ig_user_id(
    fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    graph_redactor.register(meta_like_canary)
    rt = ReadRuntime(Settings(), SecretStr(meta_like_canary), graph_redactor, "en", token_source="env")
    result = await call_tool(_server(rt, graph_redactor), "list_comments", {"media_id": "17900000001"})
    assert result.is_error
    assert t("tool.missing_ig_user_id", "en") in result_json(result)
    assert len(fake_graph.calls) == 0


async def test_get_only_and_descriptions_constant(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(COMMENTS).respond(
        200, json=comments_page_payload([comment_payload(text="SECRET-COMMENT-TEXT")])
    )
    fake_graph.get(REPLIES).respond(200, json=replies_payload([]))
    server = _server(read_runtime, graph_redactor)
    await call_tool(server, "list_comments", {"media_id": "17900000001"})
    await call_tool(server, "list_comment_replies", {"comment_id": "18000000001"})
    assert {c.request.method for c in fake_graph.calls} == {"GET"}
    for tool in await list_tools(server):
        assert "SECRET-COMMENT-TEXT" not in (tool.description or "")


def test_registry_includes_comments(read_runtime: ReadRuntime) -> None:
    from feedhelm_mcp.config.settings import load_settings

    names = {s.name for s in build_read_specs(read_runtime, load_settings(), "0.1.0")}
    assert set(NAMES) <= names
