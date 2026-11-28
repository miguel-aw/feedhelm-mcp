"""Runner health (Phase 8): one pure value, one plain key."""

from dataclasses import replace

import pytest

from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.scheduling.status import RunnerStatus, runner_health

NOW = 2_000_000_000.0
OK = RunnerStatus(
    platform_supported=True,
    installed=True,
    loaded=True,
    program_exists=True,
    last_tick_at=NOW - 60,
    halted_reason=None,
    blocked_until=None,
)


def health(status: RunnerStatus) -> str:
    return runner_health(status, NOW, 180)


def test_ok() -> None:
    assert health(OK) == "sched.runner_ok"


def test_unsupported_platform_wins() -> None:
    assert health(replace(OK, platform_supported=False, installed=False)) == "sched.runner_not_available_here"


def test_not_installed() -> None:
    assert health(replace(OK, installed=False)) == "sched.runner_not_installed"


def test_halted_beats_stale_and_not_loaded() -> None:
    assert health(replace(OK, halted_reason="lock", loaded=False, last_tick_at=None)) == "sched.runner_halted"


def test_not_loaded_or_program_missing() -> None:
    assert health(replace(OK, loaded=False)) == "sched.runner_not_loaded"
    assert health(replace(OK, program_exists=False)) == "sched.runner_not_loaded"


def test_unknown_loaded_state_is_not_an_error() -> None:
    assert health(replace(OK, loaded=None)) == "sched.runner_ok"


def test_stale_or_never_ticked() -> None:
    assert health(replace(OK, last_tick_at=NOW - 181)) == "sched.runner_stale"
    assert health(replace(OK, last_tick_at=None)) == "sched.runner_stale"
    assert health(replace(OK, last_tick_at=NOW - 180)) == "sched.runner_ok"


@pytest.mark.parametrize(
    "key",
    ["ok", "not_installed", "not_loaded", "halted", "stale", "not_available_here"],
)
def test_every_health_key_has_both_languages(key: str) -> None:
    entry = MESSAGES[f"sched.runner_{key}"]
    assert entry["en"] and entry["pt-BR"] and entry["en"] != entry["pt-BR"]  # type: ignore[index]
