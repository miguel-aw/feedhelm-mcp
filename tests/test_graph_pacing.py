"""Request pacer: serialization, spacing, cooldown after rate limit, lock-out on account lock."""

import asyncio

import pytest

from feedhelm_mcp.graph.errors import (
    AccountLockedError,
    ErrorKind,
    RateLimitedError,
)
from feedhelm_mcp.graph.pacing import (
    DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS,
    RequestPacer,
)
from tests.fakes.clock import FakeClock


def _pacer(clock: FakeClock, interval: float = 1.0) -> RequestPacer:
    return RequestPacer(interval, clock=clock.now, sleep=clock.sleep)


def _rate(minutes: int | None = None) -> RateLimitedError:
    return RateLimitedError(
        kind=ErrorKind.RATE_LIMITED,
        hint_key="fix.rate_limited",
        code=4,
        retry_after_minutes=minutes,
        meta_message="secret words",
    )


def _lock() -> AccountLockedError:
    return AccountLockedError(
        kind=ErrorKind.ACCOUNT_LOCKED,
        hint_key="fix.account_locked",
        code=200,
        subcode=5258005,
        meta_message="secret words",
    )


async def test_first_slot_does_not_sleep_second_waits_interval() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    async with pacer.slot("acct"):
        pass
    assert clock.sleeps == []
    async with pacer.slot("acct"):
        pass
    assert clock.sleeps == [1.0]


async def test_slot_after_interval_has_no_sleep() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    async with pacer.slot("acct"):
        pass
    clock.advance(3.0)
    async with pacer.slot("acct"):
        pass
    assert clock.sleeps == []


async def test_zero_interval_never_sleeps() -> None:
    clock = FakeClock()
    pacer = _pacer(clock, 0)
    for _ in range(3):
        async with pacer.slot("acct"):
            pass
    assert clock.sleeps == []


async def test_concurrent_slots_are_serialized_and_spaced() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    inside = 0
    peak = 0

    async def worker() -> None:
        nonlocal inside, peak
        async with pacer.slot("acct"):
            inside += 1
            peak = max(peak, inside)
            await asyncio.sleep(0)
            inside -= 1

    await asyncio.gather(worker(), worker(), worker())
    assert peak == 1
    assert clock.sleeps == [1.0, 1.0]


async def test_keys_do_not_wait_on_each_other() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    async with pacer.slot("acct"):
        pass
    async with pacer.slot("app"):
        pass
    assert clock.sleeps == []


async def test_rate_limit_block_refuses_then_recovers() -> None:
    clock = FakeClock()
    pacer = _pacer(clock, 0)
    pacer.block("acct", _rate())
    entered = False
    with pytest.raises(RateLimitedError) as info:
        async with pacer.slot("acct"):
            entered = True
    assert not entered
    assert info.value.local is True
    assert info.value.hint_key == "fix.rate_limited"
    assert info.value.meta_message == ""
    clock.advance(DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS + 1)
    async with pacer.slot("acct"):
        pass


async def test_block_honours_explicit_seconds() -> None:
    clock = FakeClock()
    pacer = _pacer(clock, 0)
    pacer.block("acct", _rate(), seconds=420)
    clock.advance(419)
    with pytest.raises(RateLimitedError):
        async with pacer.slot("acct"):
            pass
    clock.advance(2)
    async with pacer.slot("acct"):
        pass


async def test_block_uses_regain_minutes_from_error() -> None:
    clock = FakeClock()
    pacer = _pacer(clock, 0)
    pacer.block("acct", _rate(minutes=5))
    clock.advance(299)
    with pytest.raises(RateLimitedError):
        async with pacer.slot("acct"):
            pass
    clock.advance(2)
    async with pacer.slot("acct"):
        pass


async def test_rate_block_is_per_key() -> None:
    clock = FakeClock()
    pacer = _pacer(clock, 0)
    pacer.block("acct", _rate())
    async with pacer.slot("other"):
        pass


async def test_account_lock_stops_every_key_forever() -> None:
    clock = FakeClock()
    pacer = _pacer(clock, 0)
    pacer.block_all(_lock())
    for key in ("acct", "app", "other"):
        with pytest.raises(AccountLockedError) as info:
            async with pacer.slot(key):
                pytest.fail("body must not run")
        assert info.value.local is True
        assert info.value.code == 200
        assert info.value.subcode == 5258005
        assert info.value.meta_message == ""
    clock.advance(86400)
    with pytest.raises(AccountLockedError):
        async with pacer.slot("acct"):
            pass


async def test_refusal_does_not_leak_remaining_time() -> None:
    clock = FakeClock()
    pacer = _pacer(clock, 0)
    pacer.block("acct", _rate(), seconds=300)
    with pytest.raises(RateLimitedError) as info:
        async with pacer.slot("acct"):
            pass
    assert info.value.retry_after_minutes is None


def test_locks_are_lazy() -> None:
    pacer = RequestPacer(1.0)
    assert pacer._locks == {}


def test_negative_interval_rejected() -> None:
    with pytest.raises(ValueError, match="interval"):
        RequestPacer(-1.0)
