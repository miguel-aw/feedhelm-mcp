"""Comments read service: fields, untrusted marking, no commenter ids, cursor-only paging."""

import json

import pytest
import respx

from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.services.comments import (
    COMMENT_FIELDS,
    COMMENT_PAGE_MAX,
    COMMENT_TEXT_MAX_CHARS,
    USERNAME_MAX_CHARS,
    list_comments,
    list_replies,
)
from tests.fakes.graph_fixtures import (
    comment_payload,
    comment_with_replies,
    comments_page_payload,
    hostile_texts,
    replies_payload,
)

IG = "1784000000"
MEDIA = "1790000000001"
COMMENTS = f"/v27.0/{MEDIA}/comments"
REPLIES = "/v27.0/18000000001/replies"


async def test_list_sends_fields_and_limit(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    route = fake_graph.get(COMMENTS).respond(200, json=comments_page_payload([comment_payload()]))
    page = await list_comments(graph_client, MEDIA, IG, limit=20, after=None, include_replies=False)
    params = route.calls[0].request.url.params
    assert params["fields"] == COMMENT_FIELDS == "id,text,timestamp,username,like_count,hidden"
    assert params["limit"] == "20"
    assert "after" not in params
    assert len(page.items) == 1
    assert page.untrusted_notice == UNTRUSTED_NOTICE


async def test_include_replies_appends_expansion(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.get(COMMENTS).respond(200, json=comments_page_payload([]))
    await list_comments(graph_client, MEDIA, IG, limit=5, after=None, include_replies=True)
    fields = route.calls[0].request.url.params["fields"]
    assert fields == COMMENT_FIELDS + ",replies{" + COMMENT_FIELDS + "}"


async def test_fields_never_request_commenter_ids(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.get(COMMENTS).respond(200, json=comments_page_payload([comment_payload()]))
    page = await list_comments(graph_client, MEDIA, IG, limit=5, after=None, include_replies=True)
    fields = route.calls[0].request.url.params["fields"]
    for banned in ("from", "user", "parent_id"):
        assert banned not in fields.replace("replies", "").split(",")
        assert f"{banned}{{" not in fields
    assert '"from"' not in page.model_dump_json()


async def test_text_and_username_are_untrusted(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    fake_graph.get(COMMENTS).respond(200, json=comments_page_payload([comment_payload()]))
    page = await list_comments(graph_client, MEDIA, IG, limit=5, after=None, include_replies=False)
    item = page.items[0]
    assert item.text is not None and item.text.untrusted is True and item.text.origin == "comment"
    assert item.username is not None and item.username.origin == "username"
    assert item.like_count == 3
    assert item.hidden is False
    assert item.timestamp is not None and item.timestamp.year == 2026


async def test_caps(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    fake_graph.get(COMMENTS).respond(
        200,
        json=comments_page_payload([comment_payload(text="x" * 5000, username="u" * 500)]),
    )
    page = await list_comments(graph_client, MEDIA, IG, limit=5, after=None, include_replies=False)
    assert page.items[0].text is not None and len(page.items[0].text.text) == COMMENT_TEXT_MAX_CHARS
    assert page.items[0].username is not None and len(page.items[0].username.text) == USERNAME_MAX_CHARS


async def test_inline_replies_and_more_flag(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    reply = comment_payload(id="18000000002", text="a reply")
    fake_graph.get(COMMENTS).respond(
        200,
        json=comments_page_payload(
            [comment_with_replies([reply], has_next=True), comment_with_replies([reply])]
        ),
    )
    page = await list_comments(graph_client, MEDIA, IG, limit=5, after=None, include_replies=True)
    first, second = page.items
    assert first.replies is not None and first.replies[0].text is not None
    assert first.replies[0].text.origin == "comment"
    assert first.more_replies is True
    assert second.more_replies is False


async def test_replies_without_expansion_is_none(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    fake_graph.get(COMMENTS).respond(200, json=comments_page_payload([comment_payload()]))
    page = await list_comments(graph_client, MEDIA, IG, limit=5, after=None, include_replies=False)
    assert page.items[0].replies is None
    assert page.items[0].more_replies is False


async def test_list_replies_path_and_fields(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    route = fake_graph.get(REPLIES).respond(200, json=replies_payload([comment_payload(id="18000000002")]))
    page = await list_replies(graph_client, "18000000001", IG, limit=10, after=None)
    params = route.calls[0].request.url.params
    assert params["fields"] == COMMENT_FIELDS
    assert params["limit"] == "10"
    assert page.items[0].id == "18000000002"


async def test_next_cursor_only_with_next(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    fake_graph.get(COMMENTS).respond(
        200, json=comments_page_payload([comment_payload()], after="PAGE2", has_next=True)
    )
    page = await list_comments(graph_client, MEDIA, IG, limit=5, after=None, include_replies=False)
    assert page.next_cursor == "PAGE2"
    assert "graph.facebook.com" not in page.model_dump_json()
    fake_graph.get(COMMENTS).respond(200, json=comments_page_payload([comment_payload()], after="PAGE2"))
    last = await list_comments(graph_client, MEDIA, IG, limit=5, after=None, include_replies=False)
    assert last.next_cursor is None


async def test_after_cursor_sent(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    route = fake_graph.get(COMMENTS).respond(200, json=comments_page_payload([]))
    await list_comments(graph_client, MEDIA, IG, limit=5, after="PAGE2", include_replies=False)
    assert route.calls[0].request.url.params["after"] == "PAGE2"


@pytest.mark.parametrize("limit", [0, COMMENT_PAGE_MAX + 1, -3])
async def test_bad_limit_before_request(
    graph_client: GraphClient, fake_graph: respx.MockRouter, limit: int
) -> None:
    with pytest.raises(ValueError):
        await list_comments(graph_client, MEDIA, IG, limit=limit, after=None, include_replies=False)
    with pytest.raises(ValueError):
        await list_replies(graph_client, "18000000001", IG, limit=limit, after=None)
    assert len(fake_graph.calls) == 0


async def test_bad_cursor_before_request(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    with pytest.raises(ValueError):
        await list_comments(graph_client, MEDIA, IG, limit=5, after="a b&x=1", include_replies=False)
    with pytest.raises(ValueError):
        await list_replies(graph_client, "18000000001", IG, limit=5, after="http://x")
    assert len(fake_graph.calls) == 0


async def test_hostile_texts_stay_in_text_field(
    graph_client: GraphClient, fake_graph: respx.MockRouter, meta_like_canary: str
) -> None:
    hostile = hostile_texts(meta_like_canary)
    fake_graph.get(COMMENTS).respond(
        200,
        json=comments_page_payload(
            [comment_payload(id=str(18000000100 + i), text=text) for i, text in enumerate(hostile)]
        ),
    )
    page = await list_comments(graph_client, MEDIA, IG, limit=25, after=None, include_replies=False)
    dumped = page.model_dump_json()
    assert chr(0x202E) not in dumped and chr(7) not in dumped
    decoded = json.loads(dumped)
    for item in decoded["items"]:
        assert item["text"]["untrusted"] is True
        assert set(item["text"]) == {"untrusted", "origin", "text"}
        assert item["username"]["untrusted"] is True


async def test_missing_text_and_username_yield_none(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    fake_graph.get(COMMENTS).respond(
        200,
        json=comments_page_payload([comment_payload(text=None, username=None, like_count=None, hidden=None)]),
    )
    page = await list_comments(graph_client, MEDIA, IG, limit=5, after=None, include_replies=False)
    item = page.items[0]
    assert item.text is None and item.username is None
    assert item.like_count is None and item.hidden is None
