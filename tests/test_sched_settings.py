"""Scheduling settings (Phase 8): safe defaults, hard bounds, zone validation."""

from pathlib import Path

import pytest

from feedhelm_mcp.config.settings import ConfigError, load_settings

DEFAULTS = {
    "timezone": None,
    "schedule_late_policy": "publish_within_grace",
    "schedule_grace_minutes": 120,
    "schedule_on_time_seconds": 300,
    "schedule_min_lead_seconds": 120,
    "schedule_max_days_ahead": 60,
    "schedule_missed_keep_days": 7,
    "schedule_spool_max_mb": 2048,
    "runner_max_per_tick": 1,
    "runner_gap_seconds": 180,
    "runner_log_max_bytes": 1_048_576,
    "write_lock_wait_seconds": 10,
}


def _files(tmp_path: Path) -> dict[str, Path]:
    return {"config_file": tmp_path / "none.toml", "env_file": tmp_path / "none.env"}


def test_defaults(tmp_path: Path) -> None:
    s = load_settings(**_files(tmp_path)).settings
    for name, value in DEFAULTS.items():
        assert getattr(s, name) == value, name


@pytest.mark.parametrize(
    ("name", "low", "high"),
    [
        ("schedule_grace_minutes", 0, 1440),
        ("schedule_on_time_seconds", 0, 3600),
        ("schedule_min_lead_seconds", 0, 3600),
        ("schedule_max_days_ahead", 1, 365),
        ("schedule_missed_keep_days", 1, 30),
        ("schedule_spool_max_mb", 1, 20480),
        ("runner_max_per_tick", 1, 3),
        ("runner_gap_seconds", 60, 3600),
        ("runner_log_max_bytes", 65536, 104857600),
        ("write_lock_wait_seconds", 0, 30),
    ],
)
def test_bounds_accept_edges_and_refuse_outside(name: str, low: int, high: int, tmp_path: Path) -> None:
    for ok in (low, high):
        assert getattr(load_settings(overrides={name: ok}, **_files(tmp_path)).settings, name) == ok
    for bad in (low - 1, high + 1):
        with pytest.raises(ConfigError) as info:
            load_settings(overrides={name: bad}, **_files(tmp_path))
        assert name in str(info.value)


def test_late_policy_only_two_values(tmp_path: Path) -> None:
    s = load_settings(overrides={"schedule_late_policy": "never_late"}, **_files(tmp_path)).settings
    assert s.schedule_late_policy == "never_late"
    with pytest.raises(ConfigError):
        load_settings(overrides={"schedule_late_policy": "always"}, **_files(tmp_path))


@pytest.mark.parametrize("zone", ["America/New_York", "Europe/Lisbon", "UTC"])
def test_valid_zone_accepted(zone: str, tmp_path: Path) -> None:
    assert load_settings(overrides={"timezone": zone}, **_files(tmp_path)).settings.timezone == zone


@pytest.mark.parametrize("zone", ["Mars/Base", "../../etc/passwd", "/etc/localtime", "", "Europe/"])
def test_bad_zone_refused(zone: str, tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as info:
        load_settings(overrides={"timezone": zone}, **_files(tmp_path))
    assert "timezone" in str(info.value)
