"""Flat config.toml writer: keeps the person's lines, refuses tables, never writes secrets."""

import tomllib
from pathlib import Path

import pytest

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.setup.core.config_toml import (
    OWNED_KEYS,
    TomlOutcome,
    env_shadows,
    merge_settings,
)


def test_owned_keys_are_the_documented_six() -> None:
    assert set(OWNED_KEYS) == {
        "language",
        "approval_mode",
        "write_capabilities",
        "app_id",
        "ig_user_id",
        "timezone",
    }


def test_timezone_is_written_as_a_plain_string_and_must_be_a_name() -> None:
    result = merge_settings("", {"timezone": "Europe/Lisbon"})
    assert result.text == 'timezone = "Europe/Lisbon"\n'
    with pytest.raises(ValueError):
        merge_settings("", {"timezone": "Not/AZone"})
    with pytest.raises(ValueError):
        merge_settings("", {"timezone": ["Europe/Lisbon"]})


def test_empty_text_gets_the_line() -> None:
    result = merge_settings("", {"language": "pt-BR"})
    assert result.text == 'language = "pt-BR"\n'
    assert result.outcome is TomlOutcome.WRITTEN


def test_unrelated_lines_and_comments_kept_in_order() -> None:
    original = '# my notes\ngraph_version = "v27.0"\n\n# end\n'
    result = merge_settings(original, {"approval_mode": "confirm"})
    assert result.text == original + 'approval_mode = "confirm"\n'
    assert result.outcome is TomlOutcome.WRITTEN


def test_existing_key_replaced_in_place() -> None:
    original = '# top\nlanguage = "en"  # old\nlog_level = "INFO"\n'
    result = merge_settings(original, {"language": "pt-BR"})
    assert result.text == '# top\nlanguage = "pt-BR"\nlog_level = "INFO"\n'


def test_missing_trailing_newline_is_handled() -> None:
    result = merge_settings('log_level = "INFO"', {"language": "en"})
    assert result.text == 'log_level = "INFO"\nlanguage = "en"\n'


def test_lists_render_as_string_arrays() -> None:
    assert merge_settings("", {"write_capabilities": ["publish", "comments"]}).text == (
        'write_capabilities = ["publish", "comments"]\n'
    )
    assert merge_settings("", {"write_capabilities": []}).text == "write_capabilities = []\n"


@pytest.mark.parametrize("value", ['we"ird', "back\\slash", "new\nline", "tab\there", "ação"])
def test_values_are_escaped_and_round_trip(value: str) -> None:
    # language is validated by Settings, but the writer only guards structure: escape generically.
    text = merge_settings("", {"language": value}).text
    assert tomllib.loads(text) == {"language": value}


def test_table_header_means_needs_manual() -> None:
    original = '[section]\nkey = "v"\n'
    result = merge_settings(original, {"language": "en", "approval_mode": "auto"})
    assert result.outcome is TomlOutcome.NEEDS_MANUAL
    assert result.text == original
    assert result.lines_to_add == ['language = "en"', 'approval_mode = "auto"']


def test_inline_table_for_owned_key_means_needs_manual() -> None:
    original = "language = { a = 1 }\n"
    result = merge_settings(original, {"language": "en"})
    assert result.outcome is TomlOutcome.NEEDS_MANUAL
    assert result.text == original
    assert result.lines_to_add == ['language = "en"']


def test_invalid_toml_returns_original_untouched() -> None:
    original = "this is = = not toml\n"
    result = merge_settings(original, {"language": "en"})
    assert result.outcome is TomlOutcome.INVALID_TOML
    assert result.text == original


@pytest.mark.parametrize("key", ["access_token", "app_secret", "token", "graph_host", "log_level", "x"])
def test_key_outside_allowlist_raises(key: str) -> None:
    with pytest.raises(ValueError, match="not allowed"):
        merge_settings("", {key: "v"})


def test_secret_key_error_does_not_echo_value(canary: str) -> None:
    with pytest.raises(ValueError) as exc:
        merge_settings("", {"access_token": canary})
    assert canary not in str(exc.value)


@pytest.mark.parametrize("key", ["app_id", "ig_user_id"])
@pytest.mark.parametrize("bad", ["", "abc", "12 3", "1" * 33, "../1", "1\n2"])
def test_ids_must_be_digits(key: str, bad: str) -> None:
    with pytest.raises(ValueError):
        merge_settings("", {key: bad})


def test_ids_accepted() -> None:
    text = merge_settings("", {"app_id": "123", "ig_user_id": "1" * 32}).text
    assert tomllib.loads(text) == {"app_id": "123", "ig_user_id": "1" * 32}


def test_same_updates_twice_is_unchanged() -> None:
    updates = {"language": "en", "write_capabilities": ["publish"], "app_id": "42"}
    first = merge_settings("# keep\n", updates)
    second = merge_settings(first.text, updates)
    assert second.outcome is TomlOutcome.UNCHANGED
    assert second.text == first.text


def test_round_trip_through_load_settings(tmp_path: Path) -> None:
    updates = {
        "language": "pt-BR",
        "approval_mode": "confirm",
        "write_capabilities": ["publish", "comments"],
        "app_id": "111",
        "ig_user_id": "222",
    }
    path = tmp_path / "config.toml"
    path.write_text(merge_settings("# mine\n", updates).text)
    loaded = load_settings(config_file=path, env_file=tmp_path / "none.env")
    s = loaded.settings
    assert (s.language, s.approval_mode, s.app_id, s.ig_user_id) == ("pt-BR", "confirm", "111", "222")
    assert s.write_capabilities == ["publish", "comments"]
    for key in updates:
        assert loaded.field_sources[key] == "toml"


def test_env_shadows_reports_set_variables() -> None:
    environ = {"FEEDHELM_LANGUAGE": "en", "FEEDHELM_APP_ID": "", "OTHER": "x"}
    assert env_shadows({"language": "pt-BR", "app_id": "1", "approval_mode": "auto"}, environ) == ["language"]
