"""list_media, get_media and get_container_status through the in-process MCP client."""

from typing import Any

import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.media import media_specs
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.graph_fixtures import (
    container_payload,
    error_body,
    media_item_payload,
    media_page_payload,
)
from tests.mcp_harness import call_tool, list_tools, result_json

MEDIA = "/v27.0/1784000000/media"


def _server(rt: ReadRuntime, redactor: Redactor) -> Any:
    return build_server(
        media_specs(rt),
        redactor,
        version="0.1.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


def _data(result: Any) -> dict[str, Any]:
    assert result.structured_content is not None
    return dict(result.structured_content)


async def test_schemas(read_runtime: ReadRuntime, graph_redactor: Redactor) -> None:
    tools = {tool.name: tool for tool in await list_tools(_server(read_runtime, graph_redactor))}
    listing = tools["list_media"].input_schema["properties"]
    assert listing["limit"]["minimum"] == 1
    assert listing["limit"]["maximum"] == 25
    assert listing["limit"]["default"] == 10
    assert "maxLength" in str(listing["after"])  # strict shape checked inside feedhelm
    for name, arg in (("get_media", "media_id"), ("get_container_status", "container_id")):
        schema = tools[name].input_schema
        assert arg in schema["required"]
        assert "pattern" not in schema["properties"][arg]
        assert schema["properties"][arg]["maxLength"] == 256


async def test_pagination_roundtrip(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(MEDIA).respond(
        200, json=media_page_payload([media_item_payload()], after="CUR1", has_next=True)
    )
    server = _server(read_runtime, graph_redactor)
    first = _data(await call_tool(server, "list_media"))
    assert first["next_cursor"] == "CUR1"
    assert first["items"][0]["caption"]["untrusted"] is True
    assert first["untrusted_notice"] == UNTRUSTED_NOTICE
    await call_tool(server, "list_media", {"after": "CUR1", "limit": 5})
    assert route.calls[1].request.url.params["after"] == "CUR1"
    assert route.calls[1].request.url.params["limit"] == "5"


async def test_bad_inputs_rejected_zero_http(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    server = _server(read_runtime, graph_redactor)
    for name, args in (
        ("list_media", {"limit": 26}),
        ("list_media", {"limit": 0}),
        ("list_media", {"after": "a&b"}),
        ("get_media", {"media_id": "12ab"}),
        ("get_container_status", {"container_id": "../x"}),
    ):
        assert (await call_tool(server, name, args)).is_error
    assert len(fake_graph.calls) == 0


async def test_get_media_ai_label_and_caption(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get("/v27.0/17900000001").respond(200, json=media_item_payload(caption="z" * 1000))
    data = _data(
        await call_tool(_server(read_runtime, graph_redactor), "get_media", {"media_id": "17900000001"})
    )
    assert data["item"]["is_ai_generated"] is True
    assert len(data["item"]["caption"]["text"]) == 1000
    assert data["untrusted_notice"] == UNTRUSTED_NOTICE


async def test_container_status_tool(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get("/v27.0/17910000001").respond(200, json=container_payload("ERROR", "Error: 2207026"))
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor), "get_container_status", {"container_id": "17910000001"}
        )
    )
    assert data["status_code"] == "ERROR"
    assert data["error_subcode"] == 2207026


async def test_missing_ig_user_id(
    fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    graph_redactor.register(meta_like_canary)
    rt = ReadRuntime(Settings(), SecretStr(meta_like_canary), graph_redactor, "en", token_source="env")
    result = await call_tool(_server(rt, graph_redactor), "list_media")
    assert result.is_error
    assert t("tool.missing_ig_user_id", "en") in result_json(result)
    assert len(fake_graph.calls) == 0


async def test_not_found_100_33(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get("/v27.0/17900000001").respond(400, json=error_body(100, 33))
    result = await call_tool(_server(read_runtime, graph_redactor), "get_media", {"media_id": "17900000001"})
    assert result.is_error
    assert t("fix.not_found_or_no_access", "en") in result_json(result)


async def test_labels(read_runtime: ReadRuntime, graph_redactor: Redactor) -> None:
    tools = {tool.name: tool for tool in await list_tools(_server(read_runtime, graph_redactor))}
    for name in ("list_media", "get_media", "get_container_status"):
        annotations = tools[name].annotations
        assert annotations is not None
        assert annotations.read_only_hint is True
        assert annotations.destructive_hint is False
        assert (tools[name].description or "").startswith("Read-only.")
    assert UNTRUSTED_NOTICE in (tools["list_media"].description or "")
    assert UNTRUSTED_NOTICE in (tools["get_media"].description or "")
    for name in ("list_media", "get_media"):
        assert "temporary signed link that expires" in (tools[name].description or "")
        assert "do not store it" in (tools[name].description or "")
    assert UNTRUSTED_NOTICE not in (tools["get_container_status"].description or "")
    assert "24 hours" in (tools["get_container_status"].description or "")
    specs = {s.name: s for s in media_specs(read_runtime)}
    assert specs["list_media"].permission == "instagram_basic"
    assert specs["get_container_status"].permission == "instagram_content_publish"
    assert specs["get_container_status"].untrusted_output is False


async def test_canary_in_caption_redacted(
    read_runtime: ReadRuntime,
    fake_graph: respx.MockRouter,
    graph_redactor: Redactor,
    meta_like_canary: str,
) -> None:
    fake_graph.get(MEDIA).respond(
        200, json=media_page_payload([media_item_payload(caption=f"my key {meta_like_canary}")])
    )
    result = await call_tool(_server(read_runtime, graph_redactor), "list_media")
    assert meta_like_canary not in result_json(result)
    assert "[REDACTED]" in result_json(result)


async def test_get_only(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(MEDIA).respond(200, json=media_page_payload([]))
    fake_graph.get("/v27.0/17900000001").respond(200, json=media_item_payload())
    server = _server(read_runtime, graph_redactor)
    await call_tool(server, "list_media")
    await call_tool(server, "get_media", {"media_id": "17900000001"})
    assert {c.request.method for c in fake_graph.calls} == {"GET"}


def test_registry_includes_media(read_runtime: ReadRuntime) -> None:
    from feedhelm_mcp.config.settings import load_settings

    names = {s.name for s in build_read_specs(read_runtime, load_settings(), "0.1.0")}
    assert {"list_media", "get_media", "get_container_status"} <= names
