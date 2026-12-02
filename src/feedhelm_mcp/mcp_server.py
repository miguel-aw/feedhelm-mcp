"""MCP adapter on the official SDK. The ONLY module in the project that imports the SDK.

Tools are plain async functions described by ToolSpec. This module registers them,
converts ToolSpec flags into SDK annotations, and scrubs everything the client sees:
the wrapper scrubs results and error text, the middleware is a backstop that also
covers SDK-generated text such as argument-validation errors.
"""

import contextlib
import functools
import logging
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.shapes import check_shapes
from feedhelm_mcp.tools.spec import ToolSpec

SERVER_NAME = "feedhelm"

log = logging.getLogger(__name__)


class RedactMiddleware:
    """Backstop: scrub every handler result. Never breaks the response path."""

    def __init__(self, redactor: Redactor) -> None:
        self._redactor = redactor

    async def __call__(self, ctx: Any, call_next: Any) -> Any:
        result = await call_next(ctx)
        if result is None:
            return None
        try:
            if isinstance(result, BaseModel):
                return self._redactor.scrub_obj(result.model_dump(by_alias=True, exclude_unset=True))
            return self._redactor.scrub_obj(result)
        except Exception:  # provisional SDK API: pass through rather than fail the request
            log.warning("redaction middleware pass-through")
            return result


def _wrap(
    spec: ToolSpec,
    redactor: Redactor,
    error_text: Callable[[ToolSpec, BaseException], str] | None = None,
) -> Any:
    @functools.wraps(spec.fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            check_shapes(spec.fn, kwargs)  # strict, plain-language input check before the tool body
            result = await spec.fn(*args, **kwargs)
            scrubbed = redactor.scrub_obj(result.model_dump(mode="json"))
            return type(result).model_validate(scrubbed)
        except Exception as exc:
            message = error_text(spec, exc) if error_text is not None else safe_message(exc, redactor)
            raise ToolError(redactor.scrub(message)) from None

    return wrapper


def _adapt_lifespan(
    factory: Callable[[], AbstractAsyncContextManager[None]],
) -> Callable[[MCPServer], AbstractAsyncContextManager[None]]:
    @contextlib.asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[None]:
        async with factory():
            yield

    return lifespan


def build_server(
    specs: Sequence[ToolSpec],
    redactor: Redactor,
    version: str,
    *,
    lifespan: Callable[[], AbstractAsyncContextManager[None]] | None = None,
    error_text: Callable[[ToolSpec, BaseException], str] | None = None,
) -> MCPServer:
    server = MCPServer(
        SERVER_NAME,
        version=version,
        middleware=[RedactMiddleware(redactor)],
        lifespan=_adapt_lifespan(lifespan) if lifespan is not None else None,
    )
    for spec in specs:
        server.add_tool(
            _wrap(spec, redactor, error_text),
            name=spec.name,
            title=spec.title,
            description=spec.description,
            annotations=ToolAnnotations(
                read_only_hint=spec.read_only,
                destructive_hint=spec.destructive,
                idempotent_hint=spec.idempotent,
                open_world_hint=spec.open_world,
            ),
        )
    return server


def run_stdio(server: MCPServer) -> None:
    server.run()
