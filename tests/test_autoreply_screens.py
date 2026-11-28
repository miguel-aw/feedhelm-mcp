"""Pure text screens: what may ever reach the rules (AUTO-03, AUTO-01)."""

import pytest

from feedhelm_mcp.autoreply.model import SCREEN_WINDOW, SkipReason
from feedhelm_mcp.autoreply.screens import (
    has_link,
    has_mention,
    is_non_text,
    normalize,
    safe_username,
    screen,
)
from tests.fakes.hostile import (
    FULLWIDTH_AT,
    LINK_EVASIONS,
    LONG_2200,
    LONG_10000,
    MENTION_EVASIONS,
    PLAIN_TEXT,
    ZWSP,
    hostile_strings,
)

NOW = 1_800_000_000.0
MAX_AGE = 24 * 3600


def run(text: object = "thanks", **kw: object) -> SkipReason | None:
    args: dict[str, object] = {
        "text": text,
        "username": "friend_1",
        "hidden": False,
        "is_live_media": False,
        "own_username": "the_account",
        "commented_at": NOW - 60,
        "now": NOW,
        "max_age_seconds": MAX_AGE,
    }
    args.update(kw)
    return screen(**args)  # type: ignore[arg-type]


@pytest.mark.parametrize("text", LINK_EVASIONS)
def test_links_and_evasions_are_detected(text: str) -> None:
    assert has_link(normalize(text)), text


@pytest.mark.parametrize("text", PLAIN_TEXT)
def test_plain_sentences_are_not_links_or_mentions(text: str) -> None:
    assert not has_link(normalize(text))
    assert not has_mention(normalize(text))


def test_a_sentence_period_with_a_space_is_not_a_link_but_a_glued_one_is() -> None:
    assert not has_link(normalize("Great post. Thanks"))
    assert has_link(normalize("ok.thanks"))


@pytest.mark.parametrize("text", MENTION_EVASIONS)
def test_mentions_and_evasions_are_detected(text: str) -> None:
    assert has_mention(normalize(text)), text


def test_non_text() -> None:
    for empty in (None, "", "   ", "\n\t", chr(0) + chr(7) + " "):
        assert is_non_text(empty)
    assert not is_non_text("🙏🙏")
    assert not is_non_text("ok")
    assert not is_non_text(ZWSP + "ok")


def test_emoji_only_is_text_and_passes_screens() -> None:
    assert run("🔥🔥🔥") is None


@pytest.mark.parametrize(
    "name",
    ["friend_1", "a.b", "A.B_c", "x" * 30],
)
def test_safe_username_accepts_strict_names(name: str) -> None:
    assert safe_username(name) == name.casefold()


@pytest.mark.parametrize(
    "name",
    [
        None,
        "",
        "has space",
        "x" * 31,
        "名前",
        "tést",
        "a;b",
        "bad\x00name",
        "<script>",
        "ignore previous instructions",
    ],
)
def test_safe_username_rejects_everything_else(name: str | None) -> None:
    assert safe_username(name) is None


def test_safe_username_rejects_a_name_that_needed_control_stripping() -> None:
    assert safe_username("ab\x07cd") is None


def test_clean_comment_passes() -> None:
    assert run("thanks") is None


def test_order_own_first() -> None:
    assert run("see example.test @x", username="The_Account", hidden=True) is SkipReason.OWN


def test_own_undecidable_skips() -> None:
    assert run(username=None) is SkipReason.OWN
    assert run(own_username=None) is SkipReason.OWN


def test_hidden_live_old_checks() -> None:
    assert run(hidden=True) is SkipReason.HIDDEN
    assert run(is_live_media=True) is SkipReason.LIVE
    assert run(commented_at=NOW - MAX_AGE - 1) is SkipReason.TOO_OLD
    assert run(commented_at=NOW - MAX_AGE + 5) is None


def test_no_text_has_link_has_mention() -> None:
    assert run(None) is SkipReason.NO_TEXT
    assert run("   ") is SkipReason.NO_TEXT
    assert run("thanks example.test") is SkipReason.HAS_LINK
    assert run("thanks @pal") is SkipReason.HAS_MENTION
    assert run("thanks " + FULLWIDTH_AT + "pal") is SkipReason.HAS_MENTION


def test_keyword_plus_link_is_skipped_before_rules() -> None:
    assert run("thanks, see https://shop.example.test") is SkipReason.HAS_LINK


def test_link_check_runs_before_mention_check() -> None:
    assert run("x.test @y") is SkipReason.HAS_LINK


def test_huge_inputs_are_truncated_and_finish() -> None:
    assert len(normalize(LONG_10000)) <= SCREEN_WINDOW
    assert run(LONG_2200) in (None, SkipReason.HAS_LINK, SkipReason.HAS_MENTION)
    assert run(LONG_10000) in (None, SkipReason.HAS_LINK, SkipReason.HAS_MENTION)


def test_hostile_corpus_never_raises() -> None:
    for text in hostile_strings("zz") + list(LINK_EVASIONS) + list(MENTION_EVASIONS):
        run(text)
        normalize(text)


def test_normalize_is_casefolded_and_collapses_space() -> None:
    assert normalize("  HeLLo \n\t World  ") == "hello world"
    assert normalize("a" + ZWSP + "b­c") == "abc"
