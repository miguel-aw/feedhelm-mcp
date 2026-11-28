"""One wall-clock convention and one safety exception; safety/ never imports shell layers."""

from datetime import UTC, datetime

import pytest

from feedhelm_mcp.safety.clock import SystemWallClock, WallClock
from feedhelm_mcp.safety.problems import SafetyProblem
from tests.fakes.clock import FakeWallClock


def test_system_clock_is_utc_aware() -> None:
    now = SystemWallClock().now()
    assert now.tzinfo is not None and now.utcoffset().total_seconds() == 0  # type: ignore[union-attr]


def test_fake_clock_advances_and_satisfies_protocol() -> None:
    clock: WallClock = FakeWallClock(datetime(2026, 1, 1, tzinfo=UTC))
    assert clock.now() == datetime(2026, 1, 1, tzinfo=UTC)
    assert isinstance(clock, FakeWallClock)
    clock.advance(90)
    assert clock.now() == datetime(2026, 1, 1, 0, 1, 30, tzinfo=UTC)


def test_safety_problem_carries_key_and_fields() -> None:
    with pytest.raises(SafetyProblem) as info:
        raise SafetyProblem("write.not_enabled", capability="comments")
    assert info.value.key == "write.not_enabled"
    assert info.value.fields == {"capability": "comments"}


def test_safety_state_fixture(safety_state: tuple[object, FakeWallClock]) -> None:
    directory, clock = safety_state
    assert directory.exists()  # type: ignore[attr-defined]
    assert clock.now().tzinfo is UTC
