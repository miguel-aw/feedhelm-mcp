"""list_collaboration_invites, list_collaborative_media and list_stories through the in-process client."""

import json
from typing import Any

import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.collaboration import collaboration_specs
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, READ_ONLY
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.discovery_payloads import cursor_only_page, foreign_media, invites_payload
from tests.fakes.graph_fixtures import comments_page_payload, hostile_texts
from tests.mcp_harness import call_tool, list_tools, result_json

IG = "/v27.0/1784000000"
NAMES = ("list_collaboration_invites", "list_collaborative_media", "list_stories")


def _server(rt: ReadRuntime, redactor: Redactor) -> Any:
    return build_server(
        collaboration_specs(rt),
        redactor,
        version="0.3.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


def _data(result: Any) -> dict[str, Any]:
    assert result.structured_content is not None
    return dict(result.structured_content)


async def test_labels(read_runtime: ReadRuntime, graph_redactor: Redactor) -> None:
    tools = {tool.name: tool for tool in await list_tools(_server(read_runtime, graph_redactor))}
    assert set(tools) == set(NAMES)
    for tool in tools.values():
        description = tool.description or ""
        if tool.name == "list_stories":  # worked live 2026-12-02: no label
            assert "[EXPERIMENTAL]" not in (tool.title or "")
            assert not description.startswith(EXPERIMENTAL)
        else:
            assert (tool.title or "").startswith("[EXPERIMENTAL]")
            assert description.startswith(EXPERIMENTAL)
        assert READ_ONLY in description
        assert UNTRUSTED_NOTICE in description
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True


async def test_invites_shape_untrusted_and_no_file_link(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(f"{IG}/collaboration_invites").respond(200, json=invites_payload(after="ICUR"))
    result = await call_tool(
        _server(read_runtime, graph_redactor), "list_collaboration_invites", {"limit": 2}
    )
    params = route.calls[0].request.url.params
    assert params["limit"] == "2"
    assert "fields" not in params  # Meta documents no fields parameter for this edge
    data = _data(result)
    first = data["items"][0]
    assert first["media_id"] == "18078920227752107"
    assert first["owner_username"] == {"untrusted": True, "origin": "username", "text": "katrina_example"}
    assert first["caption"]["origin"] == "caption"
    assert data["next_cursor"] == "ICUR"
    assert "cdn.example.invalid" not in result_json(result)  # the media file link is dropped
    assert data["untrusted_notice"] == UNTRUSTED_NOTICE


async def test_invites_hostile_text(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    rows = [
        {"media_id": str(18000000000 + i), "media_owner_username": x[:40], "caption": x}
        for i, x in enumerate(hostile_texts(meta_like_canary))
    ]
    fake_graph.get(f"{IG}/collaboration_invites").respond(200, json=cursor_only_page(rows))
    result = await call_tool(_server(read_runtime, graph_redactor), "list_collaboration_invites")
    out = result_json(result)
    assert meta_like_canary not in out
    assert chr(0x202E) not in out
    block = json.loads(result.content[0].text)  # type: ignore[union-attr]
    assert all(i["caption"]["untrusted"] is True for i in block["items"])


async def test_collaborative_media_fields_and_paging(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    row = foreign_media(total_like_count=1502, total_comments_count=234, total_views_count=9000)
    body = comments_page_payload([row], after="CCUR", has_next=True)
    route = fake_graph.get(f"{IG}/collaborative_media").respond(200, json=body)
    data = _data(await call_tool(_server(read_runtime, graph_redactor), "list_collaborative_media"))
    fields = route.calls[0].request.url.params["fields"]
    assert "total_like_count" in fields and "media_url" not in fields
    assert data["items"][0]["total_like_count"] == 1502
    assert data["items"][0]["total_views_count"] == 9000
    assert data["next_cursor"] == "CCUR"


async def test_collaborative_media_last_page(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(f"{IG}/collaborative_media").respond(200, json={"data": [foreign_media()]})
    data = _data(await call_tool(_server(read_runtime, graph_redactor), "list_collaborative_media"))
    assert data["next_cursor"] is None


async def test_stories_request_and_parse(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(f"{IG}/stories").respond(
        200,
        json={
            "data": [
                {
                    "id": "17861937508009798",
                    "media_type": "IMAGE",
                    "media_product_type": "STORY",
                    "permalink": "https://www.instagram.com/stories/example/1/",
                    "timestamp": "2026-12-02T10:00:00+0000",
                    "caption": "hello",
                },
                {"id": "17862253585030136"},
            ]
        },
    )
    data = _data(await call_tool(_server(read_runtime, graph_redactor), "list_stories"))
    assert "limit" not in route.calls[0].request.url.params
    assert [i["id"] for i in data["items"]] == ["17861937508009798", "17862253585030136"]
    assert data["items"][0]["media_product_type"] == "STORY"
    assert data["items"][0]["caption"]["untrusted"] is True
    assert data["items"][1]["caption"] is None


async def test_bad_inputs_and_instagram_login(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    server = _server(read_runtime, graph_redactor)
    for name in ("list_collaboration_invites", "list_collaborative_media"):
        assert (await call_tool(server, name, {"limit": 26})).is_error
        assert (await call_tool(server, name, {"limit": 0})).is_error
        assert (await call_tool(server, name, {"after": "a b;c"})).is_error
    assert len(fake_graph.calls) == 0
    rt = ReadRuntime(
        Settings(ig_user_id="1784000000", graph_host="graph.instagram.com"),
        SecretStr(meta_like_canary),
        graph_redactor,
        "en",
        token_source="env",
    )
    with respx.mock(base_url="https://graph.instagram.com", assert_all_mocked=True) as router:
        for name in ("list_collaboration_invites", "list_collaborative_media"):
            result = await call_tool(_server(rt, graph_redactor), name)
            assert result.is_error
            assert t("tool.discovery.facebook_login_only", "en") in result_json(result)
        assert len(router.calls) == 0
