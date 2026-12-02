"""write_capabilities setting: validated, default empty, no tool depends on it yet."""

from pathlib import Path
from typing import get_args

import pytest

from feedhelm_mcp.config.capabilities import WRITE_CAPABILITIES, WriteCapability
from feedhelm_mcp.config.settings import ConfigError, load_settings
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime


def _none_file(tmp_path: Path) -> dict[str, Path]:
    return {"config_file": tmp_path / "none.toml", "env_file": tmp_path / "none.env"}


def test_default_is_empty(tmp_path: Path) -> None:
    loaded = load_settings(**_none_file(tmp_path))
    assert loaded.settings.write_capabilities == []
    assert loaded.field_sources["write_capabilities"] == "default"


def test_constants_match_literal() -> None:
    assert WRITE_CAPABILITIES == ("publish", "comments", "messages", "delete", "collaboration")
    assert get_args(WriteCapability.__value__) == WRITE_CAPABILITIES


def test_loads_from_toml(tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text('write_capabilities = ["publish", "comments"]\n')
    loaded = load_settings(config_file=toml, env_file=tmp_path / "none.env")
    assert loaded.settings.write_capabilities == ["publish", "comments"]
    assert loaded.field_sources["write_capabilities"] == "toml"


def test_env_overrides_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text('write_capabilities = ["publish", "comments"]\n')
    monkeypatch.setenv("FEEDHELM_WRITE_CAPABILITIES", '["messages"]')
    loaded = load_settings(config_file=toml, env_file=tmp_path / "none.env")
    assert loaded.settings.write_capabilities == ["messages"]
    assert loaded.field_sources["write_capabilities"] == "env"


def test_dotenv_overrides_toml(tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text('write_capabilities = ["publish"]\n')
    dotenv = tmp_path / ".env"
    dotenv.write_text('FEEDHELM_WRITE_CAPABILITIES=["delete"]\n')
    loaded = load_settings(config_file=toml, env_file=dotenv)
    assert loaded.settings.write_capabilities == ["delete"]
    assert loaded.field_sources["write_capabilities"] == "dotenv"


def test_duplicates_collapse_preserving_order(tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text('write_capabilities = ["comments", "publish", "comments", "publish"]\n')
    loaded = load_settings(config_file=toml, env_file=tmp_path / "none.env")
    assert loaded.settings.write_capabilities == ["comments", "publish"]


def test_unknown_name_is_a_config_error_naming_allowed_values(tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text('write_capabilities = ["post_everything"]\n')
    with pytest.raises(ConfigError) as exc:
        load_settings(config_file=toml, env_file=tmp_path / "none.env")
    text = str(exc.value)
    assert "write_capabilities" in text
    assert "publish" in text


def test_unknown_name_in_overrides_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_settings(overrides={"write_capabilities": ["nope"]}, **_none_file(tmp_path))


def test_wrong_type_rejected(tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text('write_capabilities = "publish"\n')
    with pytest.raises(ConfigError):
        load_settings(config_file=toml, env_file=tmp_path / "none.env")


def test_setting_capabilities_does_not_change_tool_registry(read_runtime: ReadRuntime) -> None:
    before = [s.name for s in build_read_specs(read_runtime, load_settings(), "0.1.0")]
    loaded = load_settings(overrides={"write_capabilities": ["publish", "comments", "delete"]})
    after = [s.name for s in build_read_specs(read_runtime, loaded, "0.1.0")]
    assert before == after


def test_messages_capability_adds_exactly_the_two_dm_read_tools(read_runtime: ReadRuntime) -> None:
    before = [s.name for s in build_read_specs(read_runtime, load_settings(), "0.1.0")]
    loaded = load_settings(overrides={"write_capabilities": ["messages"]})
    after = [s.name for s in build_read_specs(read_runtime, loaded, "0.1.0")]
    assert [name for name in after if name not in before] == ["list_conversations", "read_conversation"]
    assert [name for name in after if name in before] == before
