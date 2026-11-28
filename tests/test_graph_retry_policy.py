"""Retry policy: reads retry transient failures only; everything else never retries."""

import random

import pytest

from feedhelm_mcp.graph.errors import (
    KIND_CLASSES,
    ErrorKind,
    GraphError,
    GraphTransportError,
    TransientGraphError,
)
from feedhelm_mcp.graph.retry import RETRYABLE_METHODS, RetryPolicy
from tests.fakes.clock import FakeClock


def _error(kind: ErrorKind) -> GraphError:
    return KIND_CLASSES.get(kind, GraphError)(kind=kind, hint_key="fix.try_later")


def _transient() -> GraphError:
    return TransientGraphError(kind=ErrorKind.TRANSIENT, hint_key="fix.try_later")


class _UpperBound(random.Random):
    def uniform(self, a: float, b: float) -> float:
        return b


def test_retryable_methods_is_get_only() -> None:
    assert frozenset({"GET"}) == RETRYABLE_METHODS


@pytest.mark.parametrize("attempt", [1, 2])
def test_get_transient_retries_below_cap(attempt: int) -> None:
    assert RetryPolicy().should_retry("GET", _transient(), attempt) is True


def test_get_transient_stops_at_cap() -> None:
    assert RetryPolicy(max_attempts=3).should_retry("GET", _transient(), 3) is False


def test_lowercase_get_is_accepted() -> None:
    assert RetryPolicy().should_retry("get", _transient(), 1) is True


def test_transport_error_on_get_retries() -> None:
    assert RetryPolicy().should_retry("GET", GraphTransportError(type_name="ConnectError"), 1) is True


@pytest.mark.parametrize("method", ["POST", "DELETE", "PUT", "post", "PATCH", ""])
@pytest.mark.parametrize("attempt", [1, 2])
def test_non_get_is_never_retried(method: str, attempt: int) -> None:
    assert RetryPolicy().should_retry(method, _transient(), attempt) is False


@pytest.mark.parametrize("kind", [k for k in ErrorKind if k is not ErrorKind.TRANSIENT])
def test_non_transient_kinds_never_retry(kind: ErrorKind) -> None:
    assert RetryPolicy().should_retry("GET", _error(kind), 1) is False


@pytest.mark.parametrize("attempt", [1, 2, 3, 4, 5, 6])
def test_delay_is_within_capped_exponential_bound(attempt: int) -> None:
    policy = RetryPolicy()
    rng = random.Random(7)  # noqa: S311 - seeded jitter in a test, not security
    for _ in range(20):
        value = policy.delay(attempt, rng)
        assert 0 <= value <= min(8.0, 1.0 * 2.0 ** (attempt - 1))


def test_delay_sequence_at_upper_bound() -> None:
    policy = RetryPolicy()
    rng = _UpperBound()
    assert [policy.delay(n, rng) for n in range(1, 6)] == [1.0, 2.0, 4.0, 8.0, 8.0]


@pytest.mark.parametrize(
    "kwargs",
    [{"max_attempts": 0}, {"base": 0}, {"base": -1.0}, {"factor": 0.5}, {"cap": 0.5}],
)
def test_invalid_policy_rejected(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="retry"):
        RetryPolicy(**kwargs)  # type: ignore[arg-type]


async def test_fake_clock_records_and_advances() -> None:
    clock = FakeClock()
    assert clock.now() == 1000.0
    await clock.sleep(2.5)
    await clock.sleep(0)
    assert clock.sleeps == [2.5, 0]
    assert clock.now() == 1002.5
