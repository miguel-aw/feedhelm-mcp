"""Read-only Graph facade: dry-run code can read but has no structural way to write."""

import ast
from pathlib import Path
from typing import Any

import pytest
import respx

from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph, make_reader, make_writer
from feedhelm_mcp.services.reader import GraphReader
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.graph_fixtures import ig_account_payload

IG = "/v27.0/1784000000"
SAFETY = Path(__file__).resolve().parent.parent / "src" / "feedhelm_mcp" / "safety"


class FakeClient:
    def __init__(self) -> None:
        self.gets: list[tuple[Any, ...]] = []
        self.posts: list[tuple[Any, ...]] = []
        self.deletes: list[tuple[Any, ...]] = []

    async def get(self, *segments: str, params: Any = None, account_key: str = "default") -> str:
        self.gets.append((segments, params, account_key))
        return "got"

    async def post(self, *segments: str, data: Any = None, account_key: str = "default") -> str:
        self.posts.append((segments, data, account_key))
        return "posted"

    async def delete(self, *segments: str, account_key: str = "default") -> str:
        self.deletes.append((segments, account_key))
        return "deleted"


def test_reader_has_no_post_and_no_client_reference() -> None:
    client = FakeClient()
    reader = make_reader(client)  # type: ignore[arg-type]
    assert isinstance(reader, ReadOnlyGraph)
    assert not hasattr(reader, "post")
    assert getattr(reader, "_client", None) is None
    reachable = list(vars(reader).values()) if hasattr(reader, "__dict__") else []
    reachable += [getattr(reader, name, None) for name in dir(reader)]
    assert not any(isinstance(v, GraphClient | FakeClient) for v in reachable)
    with pytest.raises(AttributeError):
        reader.extra = 1  # type: ignore[attr-defined]


async def test_reader_delegates_get() -> None:
    client = FakeClient()
    reader = make_reader(client)  # type: ignore[arg-type]
    assert await reader.get("a", "b", params={"fields": "id"}, account_key="k") == "got"  # type: ignore[comparison-overlap]
    assert client.gets == [(("a", "b"), {"fields": "id"}, "k")]


async def test_writer_exposes_post_only_and_never_retries() -> None:
    client = FakeClient()
    writer: GraphWriter = make_writer(client)  # type: ignore[arg-type]
    assert not hasattr(writer, "get") and getattr(writer, "_client", None) is None
    assert await writer.post("x", data={"a": 1}) == "posted"  # type: ignore[comparison-overlap]
    assert client.posts == [(("x",), {"a": 1}, "default")] and client.gets == []


def test_reader_satisfies_graph_reader_protocol() -> None:
    reader: GraphReader = make_reader(FakeClient())  # type: ignore[arg-type]
    assert reader is not None


async def test_read_through_facade_passes_get_only_guard(
    get_only_graph: respx.MockRouter, graph_client: GraphClient
) -> None:
    get_only_graph.get(IG).respond(200, json=ig_account_payload())
    reader = make_reader(graph_client)
    response = await reader.get("1784000000", params={"fields": "id"})
    assert response.status == 200


async def test_get_only_guard_catches_a_post(
    get_only_graph: respx.MockRouter, graph_client: GraphClient
) -> None:
    with pytest.raises(AssertionError):
        await graph_client.post("1784000000", "media", data={"a": "b"})
    assert get_only_graph.forbidden_calls  # type: ignore[attr-defined]
    get_only_graph.forbidden_calls.clear()  # type: ignore[attr-defined]


# ---- runtime accessors ----


async def test_runtime_reader_and_writer_share_the_client(
    read_runtime: ReadRuntime, get_only_graph: respx.MockRouter
) -> None:
    get_only_graph.get(IG).respond(200, json=ig_account_payload())
    async with read_runtime.session():
        reader = read_runtime.reader()
        writer = read_runtime.writer()
        assert not hasattr(reader, "post")
        response = await reader.get("1784000000", params={"fields": "id"})
        assert response.status == 200
        assert hasattr(writer, "post")
        with pytest.raises(AttributeError):
            reader.post  # type: ignore[attr-defined]  # noqa: B018


async def test_runtime_writer_posts_once_through_the_shared_client(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.post(f"{IG}/media").respond(200, json={"id": "9"})
    async with read_runtime.session():
        response = await read_runtime.writer().post("1784000000", "media", data={"a": "b"})
    assert response.data["id"] == "9" and route.call_count == 1


def test_runtime_reader_needs_a_token_and_a_session(
    read_runtime: ReadRuntime, read_runtime_no_token: ReadRuntime
) -> None:
    from feedhelm_mcp.graph.errors import GraphError, GraphUsageError

    with pytest.raises(GraphError):
        read_runtime_no_token.reader()
    with pytest.raises(GraphError):
        read_runtime_no_token.writer()
    with pytest.raises(GraphUsageError):
        read_runtime.reader()
    with pytest.raises(GraphUsageError):
        read_runtime.writer()


def test_only_guard_and_wiring_may_ask_for_the_writer() -> None:
    offenders = []
    for path in SAFETY.rglob("*.py"):
        if path.name in {"guard.py", "wiring.py"}:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr == "writer":
                offenders.append(path.name)
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "make_writer"
            ):
                if path.name != "facade.py":
                    offenders.append(path.name)
    assert offenders == []


async def test_writer_delegates_delete_once_and_holds_no_client() -> None:
    client = FakeClient()
    writer = make_writer(client)  # type: ignore[arg-type]
    assert await writer.delete("77", account_key="k") == "deleted"  # type: ignore[comparison-overlap]
    assert client.deletes == [(("77",), "k")]
    assert type(writer).__slots__ == ("_delete", "_post")  # type: ignore[attr-defined]
    assert not any(isinstance(getattr(writer, n, None), FakeClient) for n in dir(writer))


def test_reader_has_neither_post_nor_delete() -> None:
    reader = make_reader(FakeClient())  # type: ignore[arg-type]
    assert not hasattr(reader, "post") and not hasattr(reader, "delete")
