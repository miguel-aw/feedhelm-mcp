"""Cursor helpers and the GET-only reader protocol."""

import typing
from collections.abc import Mapping

import pytest

from feedhelm_mcp.graph.client import DEFAULT_ACCOUNT_KEY, GraphResponse, Params
from feedhelm_mcp.services.account import read_account, read_publishing_limit
from feedhelm_mcp.services.paging import CURSOR_PATTERN, next_cursor, valid_cursor
from feedhelm_mcp.services.reader import GraphReader
from tests.fakes.graph_fixtures import ig_account_payload, publishing_limit_payload


def _page(after: object = "QVFI", nxt: object = "https://example.invalid/next") -> dict[str, object]:
    paging: dict[str, object] = {"cursors": {"after": after, "before": "QVFH"}}
    if nxt is not None:
        paging["next"] = nxt
    return {"data": [], "paging": paging}


def test_next_cursor_returns_after() -> None:
    assert next_cursor(_page()) == "QVFI"


@pytest.mark.parametrize("nxt", [None, ""])
def test_no_next_means_end(nxt: object) -> None:
    assert next_cursor(_page(nxt=nxt)) is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"paging": "x"},
        {"paging": {"next": "u", "cursors": "x"}},
        {"paging": {"next": "u", "cursors": {"after": 5}}},
        {"paging": {"next": "u", "cursors": {"after": "a b"}}},
        {"paging": {"next": "u", "cursors": {}}},
    ],
)
def test_malformed_is_none(body: Mapping[str, object]) -> None:
    assert next_cursor(body) is None


def test_never_url_or_before() -> None:
    result = next_cursor(_page())
    assert result is not None
    assert "://" not in result
    assert result != "QVFH"
    assert next_cursor(_page(after="http://x")) is None


@pytest.mark.parametrize("value", ["a", "QVFI_-=", "A" * 2048])
def test_valid_cursor_accepts(value: str) -> None:
    assert valid_cursor(value)
    assert CURSOR_PATTERN.match(value)


@pytest.mark.parametrize("value", ["", "A" * 2049, "a b", "a&b", "a/b", "%2F", "http://x", "a\n"])
def test_valid_cursor_rejects(value: str) -> None:
    assert not valid_cursor(value)


def test_reader_has_get_only() -> None:
    assert "get" in GraphReader.__dict__
    assert "post" not in dir(GraphReader)
    assert typing.get_type_hints(GraphReader.get)["return"] is GraphResponse


class _FakeReader:
    def __init__(self, data: Mapping[str, object]) -> None:
        self.data = data
        self.paths: list[tuple[str, ...]] = []

    async def get(
        self, *segments: str, params: Params | None = None, account_key: str = DEFAULT_ACCOUNT_KEY
    ) -> GraphResponse:
        self.paths.append(segments)
        return GraphResponse(status=200, data=self.data, usage=None, api_version=None)


async def test_services_work_with_get_only_reader() -> None:
    reader = _FakeReader(ig_account_payload())
    account = await read_account(reader, "1784000000")
    assert account.username == "example_account"
    reader = _FakeReader(publishing_limit_payload(3))
    limit = await read_publishing_limit(reader, "1784000000")
    assert limit.quota_total == 50
