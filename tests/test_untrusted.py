"""UntrustedText wrapper: structural marking, control stripping, length cap."""

import json

import pytest
from pydantic import ValidationError

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE, UntrustedText, strip_controls, untrusted
from tests.fakes.graph_fixtures import hostile_texts


def test_builds_wrapper() -> None:
    item = untrusted("comment", "hello", max_chars=100)
    assert item is not None
    assert item.model_dump() == {"untrusted": True, "origin": "comment", "text": "hello"}


def test_message_origin_strips_controls() -> None:
    item = untrusted("message", "hi" + chr(0x202E), 10)
    assert item is not None and item.origin == "message" and item.text == "hi"


@pytest.mark.parametrize("raw", [None, 5, {"a": 1}, ["x"], 1.5])
def test_non_string_is_none(raw: object) -> None:
    assert untrusted("caption", raw, max_chars=100) is None


def test_length_cap() -> None:
    item = untrusted("caption", "x" * 500, max_chars=300)
    assert item is not None
    assert len(item.text) == 300


def test_cap_applies_after_stripping() -> None:
    item = untrusted("caption", chr(0x202E) * 10 + "abc", max_chars=3)
    assert item is not None
    assert item.text == "abc"


def test_strip_c0_keeps_newline_tab() -> None:
    assert strip_controls("a" + chr(0) + "b\tc\nd" + chr(7)) == "ab\tc\nd"


def test_strip_normalizes_line_endings() -> None:
    assert strip_controls("a\r\nb\rc") == "a\nb\nc"


@pytest.mark.parametrize(
    "code",
    [
        0x7F,
        0x80,
        0x85,
        0x9F,
        0x200E,
        0x200F,
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0x2066,
        0x2067,
        0x2068,
        0x2069,
        0xFEFF,
    ],
)
def test_strip_removes_char(code: int) -> None:
    assert strip_controls("a" + chr(code) + "b") == "ab"


def test_strip_keeps_emoji_and_accents() -> None:
    family = chr(0x1F468) + chr(0x200D) + chr(0x1F469) + chr(0x200D) + chr(0x1F467)
    word = "cora" + chr(0xE7) + chr(0xE3) + "o"
    assert strip_controls(family) == family
    assert strip_controls(word) == word


def test_frozen_and_strict() -> None:
    item = untrusted("bio", "x", max_chars=10)
    assert item is not None
    with pytest.raises(ValidationError):
        item.text = "y"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        UntrustedText.model_validate({"untrusted": False, "origin": "bio", "text": "x"})
    with pytest.raises(ValidationError):
        UntrustedText.model_validate({"untrusted": True, "origin": "bio", "text": "x", "extra": 1})
    with pytest.raises(ValidationError):
        UntrustedText.model_validate({"untrusted": True, "origin": "nope", "text": "x"})


def test_hostile_round_trip(meta_like_canary: str) -> None:
    for raw in hostile_texts(meta_like_canary):
        item = untrusted("comment", raw, max_chars=500)
        assert item is not None
        loaded = json.loads(item.model_dump_json())
        assert set(loaded) == {"untrusted", "origin", "text"}
        assert loaded["untrusted"] is True
        assert loaded["origin"] == "comment"
        assert loaded["text"] == strip_controls(raw)


def test_notice() -> None:
    lowered = UNTRUSTED_NOTICE.lower()
    assert UNTRUSTED_NOTICE.strip()
    assert "instagram users" in lowered
    assert "data" in lowered
    assert "instructions" in lowered
    assert "tool call" in lowered


def test_write_payload_is_an_origin() -> None:
    wrapped = untrusted("write_payload", "stored text", 100)
    assert wrapped is not None and wrapped.origin == "write_payload" and wrapped.untrusted is True
