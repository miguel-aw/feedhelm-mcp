"""WritePacer: spaced writes, stop on lock or rate limit, outcome classification, no retry code."""

import ast
from pathlib import Path

import pytest

from feedhelm_mcp.graph.errors import (
    AccountLockedError,
    ErrorKind,
    GraphError,
    GraphTransportError,
    RateLimitedError,
)
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.write_pacer import WriteBlocked, WritePacer, classify_outcome
from tests.fakes.clock import FakeClock

SRC = Path(__file__).resolve().parent.parent / "src" / "feedhelm_mcp" / "safety" / "write_pacer.py"


def _pacer(clock: FakeClock, interval: float = 5.0) -> WritePacer:
    return WritePacer(interval, clock=clock.now, sleep=clock.sleep)


def _rate(minutes: int | None = None) -> RateLimitedError:
    return RateLimitedError(
        kind=ErrorKind.RATE_LIMITED, hint_key="fix.rate_limited", code=4, retry_after_minutes=minutes
    )


def _lock() -> AccountLockedError:
    return AccountLockedError(
        kind=ErrorKind.ACCOUNT_LOCKED, hint_key="fix.account_locked", code=200, subcode=5258005
    )


async def test_consecutive_acquires_are_spaced_without_real_sleep() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    await pacer.acquire()
    assert clock.sleeps == []
    await pacer.acquire()
    assert clock.sleeps == [5.0]
    clock.advance(10)
    await pacer.acquire()
    assert clock.sleeps == [5.0]


async def test_zero_interval_never_waits() -> None:
    clock = FakeClock()
    pacer = _pacer(clock, 0)
    for _ in range(3):
        await pacer.acquire()
    assert clock.sleeps == []


async def test_rate_limit_blocks_with_remaining_time_and_never_sleeps_through_it() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    pacer.record_failure(_rate(minutes=3))
    with pytest.raises(WriteBlocked) as blocked:
        await pacer.acquire()
    assert blocked.value.key == "write.blocked_rate_limit" and blocked.value.fields["minutes"] == 3
    assert isinstance(blocked.value, SafetyProblem) and clock.sleeps == []
    clock.advance(181)
    await pacer.acquire()  # block ended


async def test_rate_limit_without_hint_uses_default_cooldown() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    pacer.record_failure(_rate())
    with pytest.raises(WriteBlocked) as blocked:
        await pacer.acquire()
    assert blocked.value.fields["minutes"] == 1


async def test_account_lock_blocks_for_the_life_of_the_pacer() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    pacer.record_failure(_lock())
    clock.advance(10**7)
    with pytest.raises(WriteBlocked) as blocked:
        await pacer.acquire()
    assert blocked.value.key == "write.blocked_account_lock"


async def test_other_failures_do_not_block() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    pacer.record_failure(GraphTransportError(type_name="ReadTimeout", outcome_unknown=True))
    pacer.record_failure(ValueError("x"))
    await pacer.acquire()


async def test_messaging_errors_do_not_block_but_dm_rate_limit_does() -> None:
    from feedhelm_mcp.graph.errors import error_from_response
    from feedhelm_mcp.redact.redactor import Redactor
    from tests.fakes.graph_fixtures import error_body

    clock = FakeClock()
    pacer = _pacer(clock)
    window = error_from_response(400, error_body(10, 2534022), {}, Redactor())
    assert window.kind is ErrorKind.MESSAGING_WINDOW
    assert classify_outcome(window).error_kind == "messaging_window"
    assert classify_outcome(window).status == "failed"
    pacer.record_failure(window)
    pacer.record_failure(error_from_response(400, error_body(551, None), {}, Redactor()))
    await pacer.acquire()
    pacer.record_failure(error_from_response(400, error_body(613, 2534040), {}, Redactor()))
    with pytest.raises(WriteBlocked):
        await pacer.acquire()


def test_classify_outcome_never_suggests_retry() -> None:
    unknown = classify_outcome(GraphTransportError(type_name="ReadTimeout", outcome_unknown=True))
    assert unknown.status == "unknown" and unknown.error_kind == "transport"
    lock = classify_outcome(_lock())
    assert (lock.status, lock.error_kind) == ("failed", "account_locked")
    rate = classify_outcome(_rate())
    assert (rate.status, rate.error_kind) == ("failed", "rate_limited")
    other = classify_outcome(
        GraphError(kind=ErrorKind.INVALID_REQUEST, hint_key="fix.invalid_request", code=100)
    )
    assert (other.status, other.error_kind) == ("failed", "invalid_request")
    definite_transport = classify_outcome(GraphTransportError(type_name="ConnectError"))
    assert definite_transport.status == "failed"
    surprise = classify_outcome(RuntimeError("boom"))
    assert surprise.status == "unknown" and surprise.error_kind == "unexpected"
    for outcome in (unknown, lock, rate, other, surprise):
        assert not hasattr(outcome, "retry") and not hasattr(outcome, "should_retry")


def retry_constructs(source: str) -> list[str]:
    """Loops and retry-library imports: none may exist in a module that wraps a writer."""
    hits: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.For | ast.AsyncFor | ast.While):
            hits.append(type(node).__name__)
        elif isinstance(node, ast.Import):
            hits += [a.name for a in node.names if "retry" in a.name or "tenacity" in a.name]
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module
            and ("retry" in node.module or "tenacity" in node.module)
        ):
            hits.append(node.module)
    return hits


def test_module_has_no_retry_construct() -> None:
    assert retry_constructs(SRC.read_text()) == []


def test_retry_detector_catches_planted_snippets() -> None:
    assert retry_constructs("while True:\n    await w.post()")
    assert retry_constructs("for _ in range(3):\n    await w.post()")
    assert retry_constructs("from tenacity import retry")
    assert retry_constructs("from feedhelm_mcp.graph.retry import RetryPolicy")
    assert retry_constructs("x = 1") == []


def test_refused_before_send_is_a_definite_failure() -> None:
    from feedhelm_mcp.graph.errors import GraphUsageError

    outcome = classify_outcome(GraphUsageError("credential value in parameters"))
    assert outcome.status == "failed" and outcome.error_kind == "refused_before_send"


def test_ambiguous_publish_error_is_classified_as_unknown() -> None:
    from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError

    outcome = classify_outcome(AmbiguousWriteError())
    assert (outcome.status, outcome.error_kind) == ("unknown", "publish_ambiguous")


def test_local_refusal_inside_execute_is_a_definite_failure() -> None:
    from feedhelm_mcp.safety.problems import RefusedBeforeSend
    from feedhelm_mcp.safety.write_pacer import Outcome

    assert classify_outcome(RefusedBeforeSend("fix.dm_window_closed")) == Outcome(
        "failed", "refused_before_send"
    )
    assert classify_outcome(RuntimeError("x")).status == "unknown"
