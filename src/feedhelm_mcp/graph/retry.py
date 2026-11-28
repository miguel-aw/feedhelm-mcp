"""Retry decision for Graph calls. Pure: no I/O, no sleeping.

Rule: only reads (GET) are retried, only for transient failures, only a few times.
Creating calls (POST and every other method) are never retried: a retry could
duplicate a side effect such as a published post. Rate limits and account locks are
never retried in-call, because Meta says continued calls extend the block.
"""

import random
from dataclasses import dataclass
from typing import Final

from feedhelm_mcp.graph.errors import ErrorKind, GraphError

RETRYABLE_METHODS: Final = frozenset({"GET"})


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base: float = 1.0
    factor: float = 2.0
    cap: float = 8.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("retry max_attempts must be at least 1")
        if self.base <= 0:
            raise ValueError("retry base must be positive")
        if self.factor < 1:
            raise ValueError("retry factor must be at least 1")
        if self.cap < self.base:
            raise ValueError("retry cap must not be below base")

    def should_retry(self, method: str, error: GraphError, attempt: int) -> bool:
        """attempt is the 1-based number of the attempt that just failed."""
        if method.upper() not in RETRYABLE_METHODS:
            return False
        return error.kind is ErrorKind.TRANSIENT and attempt < self.max_attempts

    def delay(self, attempt: int, rng: random.Random) -> float:
        """Full jitter: uniform between 0 and the capped exponential bound."""
        return rng.uniform(0, min(self.cap, self.base * self.factor ** (attempt - 1)))
