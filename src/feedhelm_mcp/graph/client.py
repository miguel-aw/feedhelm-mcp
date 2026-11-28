"""Async Graph client: Bearer header, validated paths, host guard, paced requests.

Callers pass path segments, never URLs. The token is unwrapped in exactly one
private helper and only ever placed in the Authorization header. POST is sent once
and never retried: after a timeout the outcome is unknown and the caller must read
state, never resend.
"""

import asyncio
import contextlib
import logging
import random
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

import httpx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.errors import (
    HINT_TOKEN_MISSING,
    ErrorKind,
    GraphError,
    GraphTransportError,
    GraphUsageError,
    error_from_response,
)
from feedhelm_mcp.graph.http import build_async_client
from feedhelm_mcp.graph.models import TokenInfo
from feedhelm_mcp.graph.pacing import RequestPacer
from feedhelm_mcp.graph.retry import RetryPolicy
from feedhelm_mcp.graph.usage import UsageSnapshot, parse_usage
from feedhelm_mcp.redact.redactor import Redactor

logger = logging.getLogger(__name__)

# Dash allowed for Instagram conversation ids; dot, slash and percent stay excluded (no traversal).
_SEGMENT = re.compile(r"^[A-Za-z0-9_-]+$")
FORBIDDEN_PARAMS: Final = frozenset(
    {"access_token", "appsecret_proof", "client_secret", "app_secret", "input_token"}
)
DEFAULT_ACCOUNT_KEY: Final = "default"
APP_ACCOUNT_KEY: Final = "app"
_APP_ID = re.compile(r"^[0-9]+$")

type Params = Mapping[str, str | int | float | bool]


@dataclass(frozen=True)
class GraphResponse:
    status: int
    data: Mapping[str, Any]
    usage: UsageSnapshot | None
    api_version: str | None


class GraphClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: Settings,
        token: SecretStr | None,
        redactor: Redactor,
        pacer: RequestPacer,
        policy: RetryPolicy,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._http = http
        self._settings = settings
        self._token = token
        self._redactor = redactor
        self._pacer = pacer
        self._policy = policy
        self._sleep = sleep
        self._rng = rng or random.Random()  # noqa: S311 - retry jitter, not security
        self._last_usage: UsageSnapshot | None = None
        self._last_api_version: str | None = None

    @property
    def last_usage(self) -> UsageSnapshot | None:
        return self._last_usage

    @property
    def last_api_version(self) -> str | None:
        return self._last_api_version

    def _bearer(self) -> str:
        if self._token is None:
            raise GraphError(kind=ErrorKind.TOKEN_MISSING, hint_key=HINT_TOKEN_MISSING, local=True)
        return self._token.get_secret_value()

    def _check_params(self, values: Params | None, bearer: str) -> None:
        for key, value in (values or {}).items():
            if key.lower() in FORBIDDEN_PARAMS:
                raise GraphUsageError("credential parameters are not allowed")
            if bearer and bearer in str(value):
                raise GraphUsageError("a credential value must not appear in parameters")

    def _build(
        self,
        method: str,
        segments: tuple[str, ...],
        params: Params | None,
        data: Params | None,
        bearer: str,
        credential_param: tuple[str, str] | None = None,
    ) -> httpx.Request:
        if not segments:
            raise GraphUsageError("a path needs at least one segment")
        if not all(_SEGMENT.match(s) for s in segments):
            raise GraphUsageError("path segments must be plain identifiers")
        self._check_params(params, bearer)
        self._check_params(data, bearer)
        if credential_param is not None:
            # The single exception, used only by inspect_token().
            if credential_param[0] != "input_token":
                raise GraphUsageError("credential parameters are not allowed")
            params = {**(params or {}), credential_param[0]: credential_param[1]}
        request = self._http.build_request(
            method,
            "/".join(segments),
            params=params,
            data=data,
            headers={"Authorization": "Bearer " + bearer},
        )
        host, _, port = self._settings.graph_host.partition(":")
        url = request.url
        if url.scheme != "https" or url.host != host.lower() or url.port != (int(port) if port else None):
            raise GraphUsageError("request target is not the configured Graph host")
        return request

    async def _send_once(
        self,
        method: str,
        segments: tuple[str, ...],
        params: Params | None,
        data: Params | None,
        account_key: str,
        attempt: int = 1,
        *,
        bearer: str,
        credential_param: tuple[str, str] | None = None,
    ) -> GraphResponse:
        failure: str | None = None
        response: httpx.Response | None = None
        async with self._pacer.slot(account_key):
            request = self._build(method, segments, params, data, bearer, credential_param)
            started = time.monotonic()
            try:
                response = await self._http.send(request)
            except httpx.TransportError as exc:
                failure = type(exc).__name__
            elapsed_ms = int((time.monotonic() - started) * 1000)
            logger.debug(
                "graph %s %s status=%s attempt=%s ms=%d",
                method,
                request.url.path,
                response.status_code if response is not None else "error",
                attempt,
                elapsed_ms,
            )
        if response is None:
            raise GraphTransportError(type_name=failure or "TransportError", outcome_unknown=method != "GET")
        return self._interpret(response, account_key)

    def _interpret(self, response: httpx.Response, account_key: str) -> GraphResponse:
        body: object
        try:
            body = response.json()
        except ValueError:
            body = None
        if not response.is_success:
            err = error_from_response(response.status_code, body, response.headers, self._redactor)
            if err.kind is ErrorKind.RATE_LIMITED:
                self._pacer.block(account_key, err)
            elif err.kind is ErrorKind.ACCOUNT_LOCKED:
                self._pacer.block_all(err)
            raise err
        data: Mapping[str, Any]
        if isinstance(body, dict):
            data = body
        elif isinstance(body, list):
            data = {"data": body}
        else:
            raise GraphError(
                kind=ErrorKind.UNKNOWN,
                hint_key="fix.unknown",
                http_status=response.status_code,
            )
        usage = parse_usage(response.headers)
        version = response.headers.get("facebook-api-version")
        self._last_usage = usage
        self._last_api_version = version
        return GraphResponse(status=response.status_code, data=data, usage=usage, api_version=version)

    async def get(
        self,
        *segments: str,
        params: Params | None = None,
        account_key: str = DEFAULT_ACCOUNT_KEY,
    ) -> GraphResponse:
        """Reads retry transient failures with jittered backoff; nothing else does."""
        return await self._get_with_retry(segments, params, account_key, bearer=self._bearer())

    async def _get_with_retry(
        self,
        segments: tuple[str, ...],
        params: Params | None,
        account_key: str,
        *,
        bearer: str,
        credential_param: tuple[str, str] | None = None,
    ) -> GraphResponse:
        attempt = 1
        while True:
            try:
                return await self._send_once(
                    "GET",
                    segments,
                    params,
                    None,
                    account_key,
                    attempt,
                    bearer=bearer,
                    credential_param=credential_param,
                )
            except GraphError as err:
                if not self._policy.should_retry("GET", err, attempt):
                    raise
            await self._sleep(self._policy.delay(attempt, self._rng))
            attempt += 1

    async def inspect_token(self, app_id: str, app_secret: SecretStr) -> TokenInfo:
        """The only call that sends a credential as a parameter (Meta documents debug_token as
        GET with input_token only). CLI-only; never expose it
        through an MCP tool. The app token goes in the Bearer header; the URL is never logged
        or attached to an error."""
        if not _APP_ID.match(app_id):
            raise GraphUsageError("app id must be digits only")
        user_token = self._bearer()
        secret = app_secret.get_secret_value()
        pair = f"{app_id}|{secret}"
        self._redactor.register(secret)
        self._redactor.register(pair)
        self._redactor.register(user_token)
        response = await self._get_with_retry(
            ("debug_token",),
            None,
            APP_ACCOUNT_KEY,
            bearer=pair,
            credential_param=("input_token", user_token),
        )
        inner = response.data.get("data")
        return TokenInfo.model_validate(inner if isinstance(inner, dict) else {})

    async def post(
        self,
        *segments: str,
        data: Params | None = None,
        account_key: str = DEFAULT_ACCOUNT_KEY,
    ) -> GraphResponse:
        """Send exactly once. Never retried: a timeout leaves the outcome unknown."""
        return await self._send_once("POST", segments, None, data, account_key, bearer=self._bearer())

    async def delete(
        self,
        *segments: str,
        account_key: str = DEFAULT_ACCOUNT_KEY,
    ) -> GraphResponse:
        """Send exactly once. Never retried: a timeout leaves the outcome unknown."""
        return await self._send_once("DELETE", segments, None, None, account_key, bearer=self._bearer())


@contextlib.asynccontextmanager
async def graph_session(
    settings: Settings,
    token: SecretStr | None,
    redactor: Redactor,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    rng: random.Random | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncIterator[GraphClient]:
    """Build a client with its pacer and policy; closes the HTTP client on exit."""
    async with build_async_client(settings, transport=transport) as http:
        pacer = RequestPacer(settings.min_request_interval_seconds, clock=clock, sleep=sleep)
        yield GraphClient(http, settings, token, redactor, pacer, RetryPolicy(), sleep=sleep, rng=rng)
