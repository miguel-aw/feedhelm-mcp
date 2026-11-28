"""Shared state for read tools: ONE Graph client (one pacer) per server process.

The SDK lifespan opens the session once, so pacing and rate-limit memory survive across
tool calls. The token object is only handed to graph_session, never unwrapped here.
Rotating the token requires restarting the MCP client.
"""

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime

import httpx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.client import GraphClient, graph_session
from feedhelm_mcp.graph.errors import HINT_TOKEN_MISSING, ErrorKind, GraphError, GraphUsageError
from feedhelm_mcp.i18n.catalog import Lang
from feedhelm_mcp.publish.resumable import ResumableUploader
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph, make_reader, make_writer
from feedhelm_mcp.services.reader import GraphReader
from feedhelm_mcp.tools.problems import ToolProblem


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ReadRuntime:
    def __init__(
        self,
        settings: Settings,
        token: SecretStr | None,
        redactor: Redactor,
        lang: Lang,
        *,
        token_source: str | None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        now: Callable[[], datetime] = _utc_now,
        transport: httpx.AsyncBaseTransport | None = None,
        rupload_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._token = token
        self._redactor = redactor
        self._lang: Lang = lang
        self._token_source = token_source
        self._clock = clock
        self._sleep = sleep
        self._now = now
        self._transport = transport
        self._rupload_transport = rupload_transport
        self._client: GraphClient | None = None

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def lang(self) -> Lang:
        return self._lang

    @property
    def redactor(self) -> Redactor:
        return self._redactor

    @property
    def token_source(self) -> str | None:
        return self._token_source

    @property
    def token_configured(self) -> bool:
        return self._token is not None

    def now(self) -> datetime:
        return self._now()

    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[None]:
        async with graph_session(
            self._settings,
            self._token,
            self._redactor,
            clock=self._clock,
            sleep=self._sleep,
            transport=self._transport,
        ) as client:
            self._client = client
            try:
                yield
            finally:
                self._client = None

    def _open_client(self) -> GraphClient:
        if self._token is None:
            raise GraphError(kind=ErrorKind.TOKEN_MISSING, hint_key=HINT_TOKEN_MISSING, local=True)
        if self._client is None:
            raise GraphUsageError("the Graph session is not open")
        return self._client

    def client(self) -> GraphReader:
        return self._open_client()

    def reader(self) -> ReadOnlyGraph:
        """Dry-run view: no post exists on it."""
        return make_reader(self._open_client())

    def writer(self) -> GraphWriter:
        """Post-only view for the guard's execute step; shares the client and its pacer."""
        return make_writer(self._open_client())

    def resumable_uploader(self) -> ResumableUploader:
        """Route B uploader with the token bound inside; the token is never returned."""
        if self._token is None:
            raise GraphError(kind=ErrorKind.TOKEN_MISSING, hint_key=HINT_TOKEN_MISSING, local=True)
        return ResumableUploader(
            self._token,
            version=self._settings.graph_version,
            timeout=self._settings.http_timeout_seconds,
            transport=self._rupload_transport,
        )

    def require_ig_user_id(self) -> str:
        if self._settings.ig_user_id is None:
            raise ToolProblem("tool.missing_ig_user_id")
        return self._settings.ig_user_id
