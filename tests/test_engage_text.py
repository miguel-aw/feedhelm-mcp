"""DM and reply text limits, bounded input types and the margin setting."""

from pathlib import Path
from typing import get_args

import pytest
from pydantic import TypeAdapter, ValidationError

from feedhelm_mcp.config.settings import ConfigError, load_settings
from feedhelm_mcp.engage.text import (
    COMMENT_REPLY_MAX_CHARS,
    DM_TEXT_MAX_BYTES,
    DM_TEXT_MAX_CHARS,
    dm_text_problems,
    reply_text_problems,
)
from feedhelm_mcp.tools.inputs import CommentText, ConversationId, DmText
from feedhelm_mcp.tools.shapes import Shape


def test_limits() -> None:
    assert (DM_TEXT_MAX_BYTES, DM_TEXT_MAX_CHARS, COMMENT_REPLY_MAX_CHARS) == (1000, 999, 2200)


def test_dm_text() -> None:
    assert dm_text_problems("Olá") == []
    accented = "ação " * 150
    assert len(accented) == 750
    assert dm_text_problems(accented) == [("too_many_bytes", len(accented.encode()))]
    assert dm_text_problems("x" * 1000) == [("too_many_chars", 1000)]
    emoji = "\U0001f600" * 300
    assert dm_text_problems(emoji) == [("too_many_bytes", 1200)]
    assert dm_text_problems("") == [("empty", 0)]
    assert dm_text_problems("  \n ") == [("empty", 0)]
    assert dm_text_problems("\x00\x07") == [("empty", 0)]


def test_reply_text() -> None:
    assert reply_text_problems("x" * 2200) == []
    assert reply_text_problems("x" * 2201) == [("too_many_chars", 2201)]
    assert reply_text_problems("  ") == [("empty", 0)]


def test_conversation_id() -> None:
    adapter = TypeAdapter(ConversationId)
    assert adapter.validate_python("aWdfZAG06-Q1x_9")
    for too_long in ("a" * 513,):  # the schema only bounds the length; the strict shape is in feedhelm
        with pytest.raises(ValidationError):
            adapter.validate_python(too_long)
    shape = next(m for m in get_args(ConversationId) if isinstance(m, Shape))
    assert shape.accepts("aWdfZAG06-Q1x_9") and shape.accepts("a" * 256)
    for bad in ("a.b", "a/b", "", "a" * 257, "a\n"):
        assert not shape.accepts(bad)


def test_text_inputs_bounded() -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(CommentText).validate_python("")
    with pytest.raises(ValidationError):
        TypeAdapter(CommentText).validate_python("x" * 2201)
    with pytest.raises(ValidationError):
        TypeAdapter(DmText).validate_python("x" * 1000)
    assert TypeAdapter(DmText).validate_python("x" * 999)


def test_margin_setting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = {"config_file": tmp_path / "none.toml", "env_file": tmp_path / "none.env"}
    assert load_settings(**files).settings.dm_window_margin_seconds == 300
    monkeypatch.setenv("FEEDHELM_DM_WINDOW_MARGIN_SECONDS", "600")
    assert load_settings(**files).settings.dm_window_margin_seconds == 600
    monkeypatch.delenv("FEEDHELM_DM_WINDOW_MARGIN_SECONDS")
    for bad in (-1, 3601):
        with pytest.raises(ConfigError):
            load_settings(overrides={"dm_window_margin_seconds": bad}, **files)
