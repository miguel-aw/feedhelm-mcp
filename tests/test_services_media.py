"""Media read service: host field sets, parsing, cursor pagination, container status."""

import json

import pytest
import respx

from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.services.media import (
    CAPTION_MAX_CHARS,
    LIST_CAPTION_CHARS,
    MEDIA_PAGE_MAX,
    get_container_status,
    get_media,
    list_media,
    media_fields,
    parse_media_item,
)
from tests.fakes.graph_fixtures import (
    container_payload,
    hostile_texts,
    media_item_payload,
    media_page_payload,
)

IG = "1784000000"
FB = "graph.facebook.com"
IGL = "graph.instagram.com"
MEDIA = f"/v27.0/{IG}/media"


def test_fields_facebook_login() -> None:
    fields = media_fields(FB).split(",")
    assert {"id", "caption", "media_product_type", "is_ai_generated", "permalink"} <= set(fields)


def test_fields_instagram_login_has_caption_not_product_type() -> None:
    fields = media_fields(IGL).split(",")
    assert "caption" in fields
    assert "media_product_type" not in fields


@pytest.mark.parametrize("host", [FB, IGL])
def test_fields_exclude_facebook_only_counters(host: str) -> None:
    fields = set(media_fields(host).split(","))
    for banned in ("reposts_count", "saved_count", "shares_count", "total_likes", "boost", "from"):
        assert banned not in fields


async def test_list_sends_fields_limit_no_after(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.get(MEDIA).respond(200, json=media_page_payload([media_item_payload()]))
    page = await list_media(graph_client, IG, FB, limit=10, after=None)
    request = route.calls[0].request
    assert request.url.params["fields"] == media_fields(FB)
    assert request.url.params["limit"] == "10"
    assert "after" not in request.url.params
    assert len(page.items) == 1


async def test_list_sends_after(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    route = fake_graph.get(MEDIA).respond(200, json=media_page_payload([]))
    await list_media(graph_client, IG, FB, limit=5, after="QVFI")
    assert route.calls[0].request.url.params["after"] == "QVFI"


async def test_cursor_only_when_next(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    fake_graph.get(MEDIA).respond(
        200, json=media_page_payload([media_item_payload()], after="CUR1", has_next=True)
    )
    page = await list_media(graph_client, IG, FB, limit=10, after=None)
    assert page.next_cursor == "CUR1"


async def test_no_cursor_without_next_and_no_urls(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    fake_graph.get(MEDIA).respond(200, json=media_page_payload([media_item_payload()], after="CUR1"))
    page = await list_media(graph_client, IG, FB, limit=10, after=None)
    assert page.next_cursor is None
    dumped = json.dumps(page.model_dump(mode="json"))
    assert "paging" not in dumped
    assert "previous" not in dumped
    assert "before" not in dumped.lower().replace("BEFORE1", "")
    assert "graph.facebook.com" not in dumped


def test_caption_truncated_in_list() -> None:
    item = parse_media_item(media_item_payload(caption="x" * 500), LIST_CAPTION_CHARS)
    assert item.caption is not None
    assert len(item.caption.text) == 300
    assert item.caption_truncated is True


def test_caption_short_not_truncated() -> None:
    item = parse_media_item(media_item_payload(), LIST_CAPTION_CHARS)
    assert item.caption_truncated is False


def test_caption_absent() -> None:
    item = parse_media_item(media_item_payload(caption=None), LIST_CAPTION_CHARS)
    assert item.caption is None
    assert item.caption_truncated is False


async def test_get_media_full_caption(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    fake_graph.get("/v27.0/17900000001").respond(200, json=media_item_payload(caption="y" * 2500))
    details = await get_media(graph_client, IG, "17900000001", FB)
    assert details.item.caption is not None
    assert len(details.item.caption.text) == CAPTION_MAX_CHARS
    assert details.untrusted_notice == UNTRUSTED_NOTICE


def test_untrusted_origins() -> None:
    item = parse_media_item(media_item_payload(), LIST_CAPTION_CHARS)
    assert item.caption is not None
    assert (item.caption.origin, item.caption.untrusted) == ("caption", True)
    assert item.alt_text is not None
    assert item.alt_text.origin == "alt_text"


def test_hostile_caption_controls_stripped() -> None:
    for text in hostile_texts("EAAxxxx"):
        item = parse_media_item(media_item_payload(caption=text), LIST_CAPTION_CHARS)
        assert item.caption is not None
        assert chr(0) not in item.caption.text
        assert chr(0x202E) not in item.caption.text


@pytest.mark.parametrize(("raw", "expected"), [(True, True), (False, False), (None, None)])
def test_is_ai_generated(raw: bool | None, expected: bool | None) -> None:
    item = parse_media_item(media_item_payload(is_ai_generated=raw), LIST_CAPTION_CHARS)
    if raw is None:
        item = parse_media_item({**media_item_payload(), "is_ai_generated": None}, LIST_CAPTION_CHARS)
    assert item.is_ai_generated is expected


def test_media_url_absent() -> None:
    item = parse_media_item(media_item_payload(media_url=None), LIST_CAPTION_CHARS)
    assert item.media_url is None
    assert item.permalink is not None
    assert item.thumbnail_url is not None


def test_timestamp_parsed_and_malformed() -> None:
    item = parse_media_item(media_item_payload(), LIST_CAPTION_CHARS)
    assert item.timestamp is not None
    assert item.timestamp.tzinfo is not None
    bad = parse_media_item(media_item_payload(timestamp="yesterday"), LIST_CAPTION_CHARS)
    assert bad.timestamp is None


def test_unknown_keys_ignored() -> None:
    item = parse_media_item(media_item_payload(brand_new_field="x"), LIST_CAPTION_CHARS)
    assert item.id == "17900000001"


async def test_non_list_data_is_empty_page(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    fake_graph.get(MEDIA).respond(200, json={"data": "nope"})
    page = await list_media(graph_client, IG, FB, limit=10, after=None)
    assert page.items == []


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("EXPIRED", "EXPIRED"),
        ("ERROR", "ERROR"),
        ("FINISHED", "FINISHED"),
        ("IN_PROGRESS", "IN_PROGRESS"),
        ("PUBLISHED", "PUBLISHED"),
        ("SOMETHING_NEW", "UNKNOWN"),
        (None, "UNKNOWN"),
    ],
)
async def test_container_status_mapping(
    graph_client: GraphClient, fake_graph: respx.MockRouter, code: str | None, expected: str
) -> None:
    route = fake_graph.get("/v27.0/17910000001").respond(200, json=container_payload(code))
    result = await get_container_status(graph_client, "17910000001", IG)
    assert result.status_code == expected
    assert route.calls[0].request.url.params["fields"] == "status_code,status"


async def test_container_error_subcode_only(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    fake_graph.get("/v27.0/17910000001").respond(
        200, json=container_payload("ERROR", "Error: 2207026 free text here")
    )
    result = await get_container_status(graph_client, "17910000001", IG)
    assert result.error_subcode == 2207026
    assert "free text" not in result.model_dump_json()


@pytest.mark.parametrize("limit", [0, MEDIA_PAGE_MAX + 1])
async def test_limit_rejected_before_request(
    graph_client: GraphClient, fake_graph: respx.MockRouter, limit: int
) -> None:
    with pytest.raises(ValueError, match="limit"):
        await list_media(graph_client, IG, FB, limit=limit, after=None)
    assert len(fake_graph.calls) == 0


async def test_bad_cursor_rejected_before_request(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    with pytest.raises(ValueError, match="cursor"):
        await list_media(graph_client, IG, FB, limit=10, after="a&b")
    assert len(fake_graph.calls) == 0
