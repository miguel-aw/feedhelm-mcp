"""Config and .env path resolution."""

from pathlib import Path

import pytest

from feedhelm_mcp.config.paths import (
    config_dir,
    resolve_config_file,
    resolve_env_file,
    state_dir,
)


def test_config_dir_uses_xdg_when_set(tmp_path: Path) -> None:
    assert config_dir() == tmp_path / "xdg" / "feedhelm"


def test_config_dir_falls_back_to_home_dot_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert config_dir() == tmp_path / "home" / ".config" / "feedhelm"


def test_config_dir_ignores_relative_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/dir")
    assert config_dir() == tmp_path / "home" / ".config" / "feedhelm"


def test_config_dir_is_never_created() -> None:
    assert not config_dir().exists()


def test_config_file_default_is_in_config_dir() -> None:
    assert resolve_config_file() == config_dir() / "config.toml"


def test_config_file_env_beats_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FEEDHELM_CONFIG", str(tmp_path / "from_env.toml"))
    assert resolve_config_file() == tmp_path / "from_env.toml"


def test_config_file_explicit_beats_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FEEDHELM_CONFIG", str(tmp_path / "from_env.toml"))
    explicit = tmp_path / "explicit.toml"
    assert resolve_config_file(explicit) == explicit


def test_config_file_expands_tilde(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FEEDHELM_CONFIG", "~/c.toml")
    assert resolve_config_file() == tmp_path / "home" / "c.toml"


def test_missing_explicit_config_is_still_returned(tmp_path: Path) -> None:
    missing = tmp_path / "nope.toml"
    assert resolve_config_file(missing) == missing
    assert not missing.exists()


def test_env_file_none_when_nothing_exists() -> None:
    assert resolve_env_file() is None


def test_env_file_prefers_config_dir_over_cwd(tmp_path: Path) -> None:
    (config_dir()).mkdir(parents=True)
    in_dir = config_dir() / ".env"
    in_dir.write_text("X=1\n")
    (tmp_path / "cwd" / ".env").write_text("X=2\n")
    assert resolve_env_file() == in_dir


def test_env_file_falls_back_to_cwd(tmp_path: Path) -> None:
    (tmp_path / "cwd" / ".env").write_text("X=2\n")
    assert resolve_env_file() == Path(".env").resolve()


def test_env_file_env_var_beats_search(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "cwd" / ".env").write_text("X=2\n")
    target = tmp_path / "custom.env"
    monkeypatch.setenv("FEEDHELM_ENV_FILE", str(target))
    assert resolve_env_file() == target


def test_env_file_explicit_beats_env_and_may_be_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("FEEDHELM_ENV_FILE", str(tmp_path / "custom.env"))
    explicit = tmp_path / "ghost.env"
    assert resolve_env_file(explicit) == explicit
    assert not explicit.exists()


def test_state_dir_uses_xdg_state_home(tmp_path: Path) -> None:
    assert state_dir() == tmp_path / "state" / "feedhelm"


def test_state_dir_falls_back_to_local_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("XDG_STATE_HOME")
    assert state_dir() == tmp_path / "home" / ".local" / "state" / "feedhelm"


def test_state_dir_ignores_relative_and_never_creates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", "relative")
    assert state_dir() == tmp_path / "home" / ".local" / "state" / "feedhelm"
    assert not state_dir().exists()
