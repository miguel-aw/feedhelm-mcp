"""Settings precedence, source reporting and secret-key rejection."""

from pathlib import Path

import pytest

from feedhelm_mcp.config.settings import ConfigError, Settings, load_settings

LAYERS = ["cli", "env", "dotenv", "toml", "default"]
VALUES = {"cli": "v90.0", "env": "v91.0", "dotenv": "v92.0", "toml": "v93.0", "default": "v27.0"}


def _setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, active: list[str]) -> dict:
    toml = tmp_path / "config.toml"
    dotenv = tmp_path / ".env"
    if "toml" in active:
        toml.write_text(f'graph_version = "{VALUES["toml"]}"\n')
    if "dotenv" in active:
        dotenv.write_text(f"FEEDHELM_GRAPH_VERSION={VALUES['dotenv']}\n")
    if "env" in active:
        monkeypatch.setenv("FEEDHELM_GRAPH_VERSION", VALUES["env"])
    overrides = {"graph_version": VALUES["cli"]} if "cli" in active else {}
    return {"config_file": toml, "env_file": dotenv, "overrides": overrides}


@pytest.mark.parametrize("winner", LAYERS)
def test_precedence_each_layer_wins_when_higher_removed(
    winner: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    active = LAYERS[LAYERS.index(winner) : -1]
    loaded = load_settings(**_setup(tmp_path, monkeypatch, active))
    assert loaded.settings.graph_version == VALUES[winner]
    assert loaded.field_sources["graph_version"] == winner


def test_defaults() -> None:
    s = load_settings().settings
    assert (s.graph_version, s.graph_host, s.approval_mode, s.log_level, s.http_timeout_seconds) == (
        "v27.0",
        "graph.facebook.com",
        "auto",
        "INFO",
        30.0,
    )


def test_sources_report_has_no_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = load_settings(**_setup(tmp_path, monkeypatch, LAYERS[:-1]))
    assert set(loaded.field_sources.values()) <= set(LAYERS)
    assert loaded.field_sources["log_level"] == "default"
    assert not any(v in repr(dict(loaded.field_sources)) for v in VALUES.values() if v != "v27.0")


def test_file_found_report(tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text('log_level = "DEBUG"\n')
    loaded = load_settings(config_file=toml, env_file=tmp_path / "missing.env")
    assert loaded.config_file == toml and loaded.config_file_found
    assert loaded.env_file == tmp_path / "missing.env" and not loaded.env_file_found
    assert loaded.settings.log_level == "DEBUG"
    assert loaded.field_sources["log_level"] == "toml"


def test_missing_files_are_skipped(tmp_path: Path) -> None:
    loaded = load_settings(config_file=tmp_path / "no.toml", env_file=None)
    assert not loaded.config_file_found
    assert loaded.env_file is None and not loaded.env_file_found


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("approval_mode", "yolo"),
        ("graph_version", "27"),
        ("http_timeout_seconds", 0),
        ("http_timeout_seconds", 301),
        ("graph_host", "https://graph.facebook.com"),
        ("graph_host", "host/path"),
        ("graph_host", ""),
    ],
)
def test_invalid_values_raise_config_error_naming_field(field: str, value: object) -> None:
    with pytest.raises(ConfigError) as exc:
        load_settings(overrides={field: value})
    assert field in str(exc.value)


def test_validation_error_never_echoes_input(canary: str) -> None:
    with pytest.raises(ConfigError) as exc:
        load_settings(overrides={"approval_mode": canary})
    assert canary not in str(exc.value)
    assert "approval_mode" in str(exc.value)


def test_invalid_env_value_does_not_echo_input(monkeypatch: pytest.MonkeyPatch, canary: str) -> None:
    monkeypatch.setenv("FEEDHELM_LOG_LEVEL", canary)
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert canary not in str(exc.value)


@pytest.mark.parametrize("key", ["access_token", "token", "app_secret", "client_secret"])
def test_token_key_in_toml_rejected_naming_only_key(key: str, tmp_path: Path, canary: str) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text(f'{key} = "{canary}"\n')
    with pytest.raises(ConfigError) as exc:
        load_settings(config_file=toml)
    msg = str(exc.value)
    assert key in msg and canary not in msg
    assert "env" in msg and "keychain" in msg and ".env" in msg


def test_token_key_in_overrides_rejected(canary: str) -> None:
    with pytest.raises(ConfigError) as exc:
        load_settings(overrides={"access_token": canary})
    assert "access_token" in str(exc.value) and canary not in str(exc.value)


def test_none_overrides_are_dropped() -> None:
    loaded = load_settings(overrides={"graph_version": None, "log_level": "ERROR"})
    assert loaded.settings.graph_version == "v27.0"
    assert loaded.field_sources["graph_version"] == "default"
    assert loaded.field_sources["log_level"] == "cli"


def test_dotenv_token_is_ignored(tmp_path: Path, canary: str) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"FEEDHELM_ACCESS_TOKEN={canary}\n")
    s = load_settings(env_file=dotenv).settings
    assert canary not in repr(s.model_dump())
    assert not hasattr(s, "access_token")


def test_settings_has_no_secret_fields() -> None:
    assert not [f for f in Settings.model_fields if "token" in f or "secret" in f]


def test_global_model_config_not_mutated(tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text('log_level = "DEBUG"\n')
    load_settings(config_file=toml, env_file=tmp_path / "x.env")
    assert Settings.model_config.get("toml_file") is None
    assert Settings.model_config.get("env_file") is None
