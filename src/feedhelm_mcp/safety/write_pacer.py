"""Pacing for writes: spacing between starts and a stop after a lock or rate limit.

This module never retries. Creating calls are not idempotent, so a failure is classified and
reported, and the caller decides (the guard never retries; the person is told what to check).
There is deliberately no loop in this file; a test enforces it.
"""

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final, Literal

from feedhelm_mcp.graph.errors import ErrorKind, GraphError, GraphTransportError, GraphUsageError
from feedhelm_mcp.graph.pacing import DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS, RequestPacer
from feedhelm_mcp.safety.problems import RefusedBeforeSend, SafetyProblem

WRITE_KEY: Final = "write"
KIND_TRANSPORT: Final = "transport"
KIND_UNEXPECTED: Final = "unexpected"
KIND_REFUSED: Final = "refused_before_send"


class AmbiguousWriteError(Exception):
    """A publish may or may not have reached Meta. The guard records it as unknown; nobody retries."""


class WriteBlocked(SafetyProblem):
    """Writes are stopped after a rate limit (until the cooldown ends) or an account lock."""


@dataclass(frozen=True)
class Outcome:
    """How a failed write ended. There is intentionally no retry decision here."""

    status: Literal["failed", "unknown"]
    error_kind: str


KIND_PUBLISH_AMBIGUOUS: Final = "publish_ambiguous"


def classify_outcome(exc: BaseException) -> Outcome:
    if isinstance(exc, AmbiguousWriteError):
        return Outcome("unknown", KIND_PUBLISH_AMBIGUOUS)
    if isinstance(exc, GraphUsageError | RefusedBeforeSend):
        return Outcome("failed", KIND_REFUSED)  # the client refused the call before any request left
    if isinstance(exc, GraphTransportError):
        return Outcome("unknown" if exc.outcome_unknown else "failed", KIND_TRANSPORT)
    if isinstance(exc, GraphError):
        return Outcome("failed", exc.kind.value)
    return Outcome("unknown", KIND_UNEXPECTED)  # not a Graph answer: it may or may not have posted


class WritePacer:
    def __init__(
        self,
        min_interval_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._inner = RequestPacer(min_interval_seconds, clock=clock, sleep=sleep)
        self._clock = clock
        self._blocked_until: float | None = None
        self._lock_error: GraphError | None = None

    def record_failure(self, exc: BaseException) -> None:
        """Remember a lock or rate limit so later writes are refused instead of slept through."""
        if not isinstance(exc, GraphError):
            return
        if exc.kind is ErrorKind.ACCOUNT_LOCKED:
            self._lock_error = exc
        elif exc.kind is ErrorKind.RATE_LIMITED:
            seconds = (
                exc.retry_after_minutes * 60.0
                if exc.retry_after_minutes is not None
                else DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS
            )
            self._blocked_until = self._clock() + seconds

    def _refuse_if_blocked(self) -> None:
        if self._lock_error is not None:
            raise WriteBlocked("write.blocked_account_lock")
        if self._blocked_until is not None and self._clock() < self._blocked_until:
            remaining = self._blocked_until - self._clock()
            raise WriteBlocked("write.blocked_rate_limit", minutes=max(1, math.ceil(remaining / 60)))
        self._blocked_until = None

    def check(self) -> None:
        """Raise WriteBlocked while a lock or rate-limit block is active; never waits."""
        self._refuse_if_blocked()

    async def acquire(self) -> None:
        """Wait for the minimum spacing, or raise WriteBlocked while a block is active."""
        self._refuse_if_blocked()
        async with self._inner.slot(WRITE_KEY):
            pass
