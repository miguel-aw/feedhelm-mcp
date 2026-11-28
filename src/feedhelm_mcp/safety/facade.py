"""Read-only and write-only views of the Graph client.

Dry-run previews receive a ReadOnlyGraph: it has no `post` and no `delete`, no slot or attribute holding the
client, so a preview cannot write even by mistake. Only the guard's execute step asks the
runtime for a GraphWriter. Both are closures over the one shared client, so pacing and
rate-limit memory stay common.
"""

from collections.abc import Awaitable
from typing import Protocol

from feedhelm_mcp.graph.client import DEFAULT_ACCOUNT_KEY, GraphResponse, Params
from feedhelm_mcp.services.reader import GraphReader


class GetFn(Protocol):
    def __call__(
        self, *segments: str, params: Params | None = None, account_key: str = DEFAULT_ACCOUNT_KEY
    ) -> Awaitable[GraphResponse]: ...


class PostFn(Protocol):
    def __call__(
        self, *segments: str, data: Params | None = None, account_key: str = DEFAULT_ACCOUNT_KEY
    ) -> Awaitable[GraphResponse]: ...


class DeleteFn(Protocol):
    def __call__(
        self, *segments: str, account_key: str = DEFAULT_ACCOUNT_KEY
    ) -> Awaitable[GraphResponse]: ...


class GraphWriter(Protocol):
    async def post(
        self,
        *segments: str,
        data: Params | None = None,
        account_key: str = DEFAULT_ACCOUNT_KEY,
    ) -> GraphResponse: ...

    async def delete(
        self,
        *segments: str,
        account_key: str = DEFAULT_ACCOUNT_KEY,
    ) -> GraphResponse: ...


class ReadOnlyGraph:
    """Satisfies GraphReader. No write method exists on this type."""

    __slots__ = ("_get",)

    def __init__(self, get: GraphReader) -> None:
        # Keep only the bound `get` callable's behaviour, not a client attribute.
        self._get = _only_get(get)

    async def get(
        self,
        *segments: str,
        params: Params | None = None,
        account_key: str = DEFAULT_ACCOUNT_KEY,
    ) -> GraphResponse:
        return await self._get(*segments, params=params, account_key=account_key)


class _Writer:
    __slots__ = ("_delete", "_post")

    def __init__(self, post_fn: GraphWriter) -> None:
        self._post = _only_post(post_fn)
        self._delete = _only_delete(post_fn)

    async def post(
        self,
        *segments: str,
        data: Params | None = None,
        account_key: str = DEFAULT_ACCOUNT_KEY,
    ) -> GraphResponse:
        """Exactly one request; never retried."""
        return await self._post(*segments, data=data, account_key=account_key)

    async def delete(self, *segments: str, account_key: str = DEFAULT_ACCOUNT_KEY) -> GraphResponse:
        """Exactly one request; never retried."""
        return await self._delete(*segments, account_key=account_key)


def _only_get(source: GraphReader) -> GetFn:
    async def get(
        *segments: str, params: Params | None = None, account_key: str = DEFAULT_ACCOUNT_KEY
    ) -> GraphResponse:
        return await source.get(*segments, params=params, account_key=account_key)

    return get


def _only_post(source: GraphWriter) -> PostFn:
    async def post(
        *segments: str, data: Params | None = None, account_key: str = DEFAULT_ACCOUNT_KEY
    ) -> GraphResponse:
        return await source.post(*segments, data=data, account_key=account_key)

    return post


def _only_delete(source: GraphWriter) -> DeleteFn:
    async def delete(*segments: str, account_key: str = DEFAULT_ACCOUNT_KEY) -> GraphResponse:
        return await source.delete(*segments, account_key=account_key)

    return delete


def make_reader(client: GraphReader) -> ReadOnlyGraph:
    return ReadOnlyGraph(client)


def make_writer(client: GraphWriter) -> GraphWriter:
    return _Writer(client)
