"""Phase 2 settings: app id, IG user id, language and pacing interval."""

from pathlib import Path

import pytest

from feedhelm_mcp.config.settings import (
    LATEST_KNOWN_GRAPH_VERSION,
    ConfigError,
    load_settings,
)


def _none_file(tmp_path: Path) -> dict[str, Path]:
    return {"config_file": tmp_path / "none.toml", "env_file": tmp_path / "none.env"}


def test_defaults(tmp_path: Path) -> None:
    s = load_settings(**_none_file(tmp_path)).settings
    assert s.app_id is None
    assert s.ig_user_id is None
    assert s.language == "auto"
    assert s.min_request_interval_seconds == 1.0
    assert s.graph_version == LATEST_KNOWN_GRAPH_VERSION == "v27.0"


@pytest.mark.parametrize(("field", "env"), [("app_id", "APP_ID"), ("ig_user_id", "IG_USER_ID")])
def test_ids_from_env_dotenv_toml(
    field: str, env: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    toml = tmp_path / "config.toml"
    dotenv = tmp_path / ".env"
    toml.write_text(f'{field} = "333"\n')
    loaded = load_settings(config_file=toml, env_file=dotenv)
    assert getattr(loaded.settings, field) == "333"
    assert loaded.field_sources[field] == "toml"
    dotenv.write_text(f"FEEDHELM_{env}=222\n")
    loaded = load_settings(config_file=toml, env_file=dotenv)
    assert getattr(loaded.settings, field) == "222"
    assert loaded.field_sources[field] == "dotenv"
    monkeypatch.setenv(f"FEEDHELM_{env}", "1234567890")
    loaded = load_settings(config_file=toml, env_file=dotenv)
    assert getattr(loaded.settings, field) == "1234567890"
    assert loaded.field_sources[field] == "env"


@pytest.mark.parametrize("field", ["app_id", "ig_user_id"])
@pytest.mark.parametrize("bad", ["abc123", "12 34", "12/34", "../x", "1" * 33, ""])
def test_bad_ids_rejected_without_echo(field: str, bad: str, tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as exc:
        load_settings(**_none_file(tmp_path), overrides={field: bad})
    assert field in str(exc.value)
    if bad:
        assert bad not in str(exc.value)


@pytest.mark.parametrize("value", ["auto", "en", "pt-BR"])
def test_language_accepts(value: str, tmp_path: Path) -> None:
    assert load_settings(**_none_file(tmp_path), overrides={"language": value}).settings.language == value


def test_language_rejects(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as exc:
        load_settings(**_none_file(tmp_path), overrides={"language": "fr"})
    assert "language" in str(exc.value)


@pytest.mark.parametrize("value", [0, 60])
def test_interval_accepts(value: int, tmp_path: Path) -> None:
    s = load_settings(**_none_file(tmp_path), overrides={"min_request_interval_seconds": value}).settings
    assert s.min_request_interval_seconds == value


@pytest.mark.parametrize("value", [-1, 61])
def test_interval_rejects(value: int, tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as exc:
        load_settings(**_none_file(tmp_path), overrides={"min_request_interval_seconds": value})
    assert "min_request_interval_seconds" in str(exc.value)


def test_app_secret_in_toml_still_rejected(tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text('app_secret = "x"\n')
    with pytest.raises(ConfigError):
        load_settings(config_file=toml, env_file=tmp_path / "none.env")
