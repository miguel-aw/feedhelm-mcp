"""Write cap, pacing, TTL and audit settings: defaults, overrides, validation."""

from pathlib import Path

import pytest

from feedhelm_mcp.config.settings import ConfigError, load_settings
from feedhelm_mcp.setup.core.config_toml import OWNED_KEYS

DEFAULTS = {
    "write_cap_per_hour": 4,
    "write_cap_per_day": 12,
    "write_burst_max": 2,
    "write_burst_window_seconds": 900,
    "write_min_interval_seconds": 300,
    "approval_ttl_seconds": 600,
    "idempotency_window_seconds": 3600,
    "audit_max_bytes": 1_000_000,
    "audit_keep_files": 5,
    "taint_window_seconds": 120,
}


def _files(tmp_path: Path) -> dict[str, Path]:
    return {"config_file": tmp_path / "none.toml", "env_file": tmp_path / "none.env"}


def test_defaults(tmp_path: Path) -> None:
    s = load_settings(**_files(tmp_path)).settings
    for name, value in DEFAULTS.items():
        assert getattr(s, name) == value, name


def test_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEEDHELM_WRITE_CAP_PER_HOUR", "3")
    assert load_settings(**_files(tmp_path)).settings.write_cap_per_hour == 3


def test_toml_override(tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text("write_cap_per_day = 7\n")
    assert load_settings(config_file=toml, env_file=tmp_path / "x.env").settings.write_cap_per_day == 7


@pytest.mark.parametrize("name", [n for n in DEFAULTS if n != "write_min_interval_seconds"])
def test_non_positive_rejected(name: str, tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_settings(overrides={name: 0}, **_files(tmp_path))


def test_min_interval_may_be_zero_but_not_negative(tmp_path: Path) -> None:
    assert load_settings(overrides={"write_min_interval_seconds": 0}, **_files(tmp_path))
    with pytest.raises(ConfigError):
        load_settings(overrides={"write_min_interval_seconds": -1}, **_files(tmp_path))


def test_not_owned_by_the_wizard() -> None:
    assert not set(DEFAULTS) & set(OWNED_KEYS)
