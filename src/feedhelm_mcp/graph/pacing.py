"""Per-account request pacing. Serializes calls per key, spaces their starts, and
refuses (without any HTTP call) while a rate-limit cooldown or an account lock is active.

Locks are created lazily inside the running loop, never at import or construction.
"""

import asyncio
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Final

from feedhelm_mcp.graph.errors import KIND_CLASSES, GraphError

DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS: Final = 60.0
ALL_KEYS: Final = "*"


class RequestPacer:
    def __init__(
        self,
        interval: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if interval < 0:
            raise ValueError("pacer interval must not be negative")
        self._interval = interval
        self._clock = clock
        self._sleep = sleep
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_start: dict[str, float] = {}
        self._blocked: dict[str, tuple[float, GraphError]] = {}

    def block(self, key: str, error: GraphError, seconds: float | None = None) -> None:
        """Refuse further requests for key until the cooldown ends."""
        if seconds is None:
            if error.retry_after_minutes is not None:
                seconds = error.retry_after_minutes * 60.0
            else:
                seconds = DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS
        self._blocked[key] = (self._clock() + seconds, error)

    def block_all(self, error: GraphError) -> None:
        """Refuse every key for the rest of this pacer's life (developer-account lock)."""
        self._blocked[ALL_KEYS] = (math.inf, error)

    def _check_blocked(self, key: str) -> None:
        now = self._clock()
        for entry_key in (ALL_KEYS, key):
            entry = self._blocked.get(entry_key)
            if entry is None:
                continue
            until, stored = entry
            if now < until:
                raise KIND_CLASSES.get(stored.kind, GraphError)(
                    kind=stored.kind,
                    hint_key=stored.hint_key,
                    code=stored.code,
                    subcode=stored.subcode,
                    local=True,
                )
            del self._blocked[entry_key]

    @asynccontextmanager
    async def slot(self, key: str) -> AsyncIterator[None]:
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            self._check_blocked(key)
            last = self._last_start.get(key)
            if last is not None and self._interval > 0:
                wait = last + self._interval - self._clock()
                if wait > 0:
                    await self._sleep(wait)
            self._last_start[key] = self._clock()
            yield
