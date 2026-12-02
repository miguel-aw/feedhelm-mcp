"""list_tagged_media, get_mention and get_public_business_profile through the in-process client."""

import json
from typing import Any

import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, READ_ONLY
from feedhelm_mcp.tools.discovery import discovery_specs
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.discovery_payloads import cursor_only_page, foreign_media, profile_payload
from tests.fakes.graph_fixtures import error_body, hostile_texts
from tests.mcp_harness import call_tool, list_tools, result_json

IG = "/v27.0/1784000000"
NAMES = ("list_tagged_media", "get_mention", "get_public_business_profile")


def _server(rt: ReadRuntime, redactor: Redactor) -> Any:
    return build_server(
        discovery_specs(rt),
        redactor,
        version="0.3.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


def _data(result: Any) -> dict[str, Any]:
    assert result.structured_content is not None
    return dict(result.structured_content)


async def test_labels_experimental_untrusted_read_only(
    read_runtime: ReadRuntime, graph_redactor: Redactor
) -> None:
    tools = {tool.name: tool for tool in await list_tools(_server(read_runtime, graph_redactor))}
    assert set(tools) == set(NAMES)
    for tool in tools.values():
        assert (tool.title or "").startswith("[EXPERIMENTAL]")
        description = tool.description or ""
        assert description.startswith(EXPERIMENTAL)
        assert READ_ONLY in description
        assert UNTRUSTED_NOTICE in description
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


async def test_tagged_media_request_shape_and_paging(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(f"{IG}/tags").respond(200, json=cursor_only_page([foreign_media()], after="CUR1"))
    server = _server(read_runtime, graph_redactor)
    first = _data(await call_tool(server, "list_tagged_media", {"limit": 5}))
    params = route.calls[0].request.url.params
    assert params["limit"] == "5"
    assert "caption" in params["fields"]
    assert "media_url" not in params["fields"]
    assert first["next_cursor"] == "CUR1"  # no `next` link in this edge: the cursor is enough
    await call_tool(server, "list_tagged_media", {"after": "CUR1"})
    assert route.calls[1].request.url.params["after"] == "CUR1"
    item = first["items"][0]
    assert item["caption"] == {"untrusted": True, "origin": "caption", "text": "Look who we met today"}
    assert item["username"]["origin"] == "username"
    assert item["like_count"] == 12


async def test_tagged_media_last_page_without_cursor(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(f"{IG}/tags").respond(200, json=cursor_only_page([foreign_media()]))
    data = _data(await call_tool(_server(read_runtime, graph_redactor), "list_tagged_media"))
    assert data["next_cursor"] is None


async def test_tagged_media_hostile_text_marked_and_redacted(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    rows = [
        foreign_media(id=str(17950000100 + i), caption=x, username=x[:30])
        for i, x in enumerate(hostile_texts(meta_like_canary))
    ]
    fake_graph.get(f"{IG}/tags").respond(200, json=cursor_only_page(rows))
    result = await call_tool(_server(read_runtime, graph_redactor), "list_tagged_media")
    out = result_json(result)
    assert meta_like_canary not in out
    assert chr(0x202E) not in out
    block = json.loads(result.content[0].text)  # type: ignore[union-attr]
    assert all(i["caption"]["untrusted"] is True for i in block["items"])
    assert block["untrusted_notice"] == UNTRUSTED_NOTICE


async def test_mention_comment_request_and_parse(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(IG).respond(
        200,
        json={
            "mentioned_comment": {
                "id": "17873440459141021",
                "text": "Shout out to @example",
                "timestamp": "2026-11-21T08:00:00+0000",
                "like_count": 4,
                "media": {"id": "17895695668004550", "permalink": "https://www.instagram.com/p/EX2/"},
            },
            "id": "1784000000",
        },
    )
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_mention",
            {"kind": "comment", "mention_id": "17873440459141021"},
        )
    )
    fields = route.calls[0].request.url.params["fields"]
    assert fields.startswith("mentioned_comment.comment_id(17873440459141021){")
    assert data["kind"] == "comment"
    assert data["text"] == {"untrusted": True, "origin": "comment", "text": "Shout out to @example"}
    assert data["media_id"] == "17895695668004550"


async def test_mention_caption_request_and_parse(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(IG).respond(
        200,
        json={
            "mentioned_media": {
                "id": "17873440459141021",
                "caption": "headquarters!",
                "media_type": "IMAGE",
                "username": "example_owner",
            }
        },
    )
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_mention",
            {"kind": "caption", "mention_id": "17873440459141021"},
        )
    )
    assert (
        route.calls[0].request.url.params["fields"].startswith("mentioned_media.media_id(17873440459141021){")
    )
    assert data["kind"] == "caption"
    assert data["username"]["origin"] == "username"


async def test_mention_refuses_a_hostile_id_before_any_request(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    server = _server(read_runtime, graph_redactor)
    for bad in ("1){id},x", "12 34", "1\n2", "abc", "", "9" * 33):
        assert (await call_tool(server, "get_mention", {"kind": "comment", "mention_id": bad})).is_error
    assert (await call_tool(server, "get_mention", {"kind": "other", "mention_id": "1"})).is_error
    assert len(fake_graph.calls) == 0


async def test_profile_request_shape_and_untrusted_marking(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(IG).respond(
        200, json=profile_payload([foreign_media(view_count=99)], after="MCUR")
    )
    result = await call_tool(
        _server(read_runtime, graph_redactor),
        "get_public_business_profile",
        {"username": "example_shop", "media_limit": 3},
    )
    fields = route.calls[0].request.url.params["fields"]
    assert fields.startswith("business_discovery.username(example_shop){id,username,name,biography")
    assert "media.limit(3){" in fields
    data = _data(result)
    assert data["followers_count"] == 2500
    assert data["biography"] == {"untrusted": True, "origin": "bio", "text": "Coffee and more. Visit us!"}
    assert data["website"]["untrusted"] is True  # a link is text, never followed
    assert data["media"][0]["view_count"] == 99
    assert data["next_cursor"] == "MCUR"
    assert len(fake_graph.calls) == 1  # one username, one call, nothing followed


async def test_profile_without_media_and_page_two(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(IG).respond(200, json=profile_payload())
    server = _server(read_runtime, graph_redactor)
    data = _data(
        await call_tool(server, "get_public_business_profile", {"username": "a.b_c", "media_limit": 0})
    )
    assert "media.limit" not in route.calls[0].request.url.params["fields"]
    assert data["media"] is None
    await call_tool(
        server, "get_public_business_profile", {"username": "a.b_c", "media_limit": 2, "after": "MCUR"}
    )
    assert "media.limit(2).after(MCUR){" in route.calls[1].request.url.params["fields"]


async def test_profile_refuses_hostile_usernames_with_zero_http(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    server = _server(read_runtime, graph_redactor)
    hostile = [
        "x){id},business_discovery.username(y",
        "name with space",
        "@name",
        "a" * 31,
        "",
        "na\nme",
        "name)",
        "name{",
        "https://example.invalid/x",
        "../x",
        "name;drop",
    ]
    for name in hostile:
        assert (await call_tool(server, "get_public_business_profile", {"username": name})).is_error, name
    assert (
        await call_tool(server, "get_public_business_profile", {"username": "ok", "media_limit": 26})
    ).is_error
    assert (
        await call_tool(server, "get_public_business_profile", {"username": "ok", "after": "a b"})
    ).is_error
    assert len(fake_graph.calls) == 0


async def test_profile_not_available_gives_a_plain_message(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(IG).respond(400, json=error_body(110, message="Invalid user id"))
    result = await call_tool(
        _server(read_runtime, graph_redactor), "get_public_business_profile", {"username": "nobody_here"}
    )
    assert result.is_error
    text = result_json(result)
    assert t("tool.discovery.profile_unavailable", "en") in text
    assert "Invalid user id" not in text  # Meta's own words never reach the model


async def test_profile_permission_error_is_not_masked(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(IG).respond(403, json=error_body(10))
    result = await call_tool(
        _server(read_runtime, graph_redactor), "get_public_business_profile", {"username": "someone"}
    )
    assert result.is_error
    assert "instagram_manage_insights" in result_json(result)


async def test_instagram_login_refuses_what_meta_documents_only_for_facebook_login(
    graph_redactor: Redactor, meta_like_canary: str
) -> None:
    graph_redactor.register(meta_like_canary)
    rt = ReadRuntime(
        Settings(ig_user_id="1784000000", graph_host="graph.instagram.com"),
        SecretStr(meta_like_canary),
        graph_redactor,
        "pt-BR",
        token_source="env",
    )
    server = _server(rt, graph_redactor)
    with respx.mock(base_url="https://graph.instagram.com", assert_all_mocked=True) as router:
        for name, args in (
            ("get_mention", {"kind": "comment", "mention_id": "1"}),
            ("get_public_business_profile", {"username": "someone"}),
        ):
            result = await call_tool(server, name, args)
            assert result.is_error
            assert t("tool.discovery.facebook_login_only", "pt-BR") in result_json(result)
        assert len(router.calls) == 0


async def test_tagged_media_works_on_instagram_login_too(
    graph_redactor: Redactor, meta_like_canary: str
) -> None:
    """Meta's Instagram Login mentions page lists GET /<ig id>/tags on graph.instagram.com."""
    graph_redactor.register(meta_like_canary)
    rt = ReadRuntime(
        Settings(ig_user_id="1784000000", graph_host="graph.instagram.com"),
        SecretStr(meta_like_canary),
        graph_redactor,
        "en",
        token_source="env",
    )
    with respx.mock(base_url="https://graph.instagram.com", assert_all_mocked=True) as router:
        route = router.get("/v27.0/1784000000/tags").respond(200, json=cursor_only_page([foreign_media()]))
        data = _data(await call_tool(_server(rt, graph_redactor), "list_tagged_media"))
        assert route.call_count == 1
    assert data["items"][0]["id"] == "17950000001"
