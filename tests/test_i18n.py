"""Bilingual catalog, t() and language resolution."""

import string

import pytest

from feedhelm_mcp.graph.errors import HINT_KEYS
from feedhelm_mcp.i18n import catalog
from feedhelm_mcp.i18n.catalog import KEY_PATTERN, MESSAGES, t
from feedhelm_mcp.i18n.language import resolve_language

LANGS = ("en", "pt-BR")
LOCK_URL = "developers.facebook.com/r/user/error"


def _fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


@pytest.mark.parametrize("key", sorted(HINT_KEYS))
def test_every_hint_key_has_both_languages(key: str) -> None:
    assert key in MESSAGES
    for lang in LANGS:
        assert MESSAGES[key][lang].strip()  # type: ignore[index]


@pytest.mark.parametrize("key", sorted(MESSAGES))
def test_placeholders_match_across_languages(key: str) -> None:
    assert _fields(MESSAGES[key]["en"]) == _fields(MESSAGES[key]["pt-BR"])


@pytest.mark.parametrize("key", sorted(MESSAGES))
def test_key_shape(key: str) -> None:
    assert KEY_PATTERN.match(key)


def test_account_locked_en() -> None:
    text = t("fix.account_locked", "en")
    assert LOCK_URL in text and "Confirm account" in text


def test_account_locked_pt() -> None:
    text = t("fix.account_locked", "pt-BR")
    assert LOCK_URL in text and "Confirmar conta" in text


def test_rate_limited_fills_minutes() -> None:
    assert "7" in t("fix.rate_limited", "pt-BR", minutes=7)
    assert "7" in t("fix.rate_limited", "en", minutes=7)


def test_missing_field_does_not_raise_and_leaves_name_visible() -> None:
    assert "{minutes}" in t("fix.rate_limited", "en")


def test_missing_key_returns_key() -> None:
    assert t("does.not.exist", "en") == "does.not.exist"


def test_pt_falls_back_to_en_only_when_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(catalog.MESSAGES, "common.tmp", {"en": "only english"})  # type: ignore[arg-type]
    assert t("common.tmp", "pt-BR") == "only english"
    monkeypatch.setitem(catalog.MESSAGES, "common.tmp", {"en": "english", "pt-BR": "portugues"})
    assert t("common.tmp", "pt-BR") == "portugues"


def test_support_details_line() -> None:
    assert t("common.support_details", "en", details="code 1") == "Details for support: code 1"
    assert t("common.support_details", "pt-BR", details="code 1") == "Detalhes para o suporte: code 1"


def test_yes_no_exist() -> None:
    for key in ("common.yes", "common.no"):
        assert all(MESSAGES[key][lang].strip() for lang in LANGS)  # type: ignore[index]


# --- language ---


def test_setting_overrides_environment() -> None:
    assert resolve_language("en", environ={"LANG": "pt_BR.UTF-8"}) == "en"
    assert resolve_language("pt-BR", environ={}) == "pt-BR"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("pt_BR.UTF-8", "pt-BR"),
        ("pt_PT", "pt-BR"),
        ("pt", "pt-BR"),
        ("en_US.UTF-8", "en"),
        ("C", "en"),
        ("POSIX", "en"),
    ],
)
def test_auto_from_lang(value: str, expected: str) -> None:
    assert resolve_language("auto", environ={"LANG": value}, getlocale=lambda: (None, None)) == expected


def test_auto_env_order() -> None:
    env = {"LC_ALL": "", "LC_MESSAGES": "pt_BR.UTF-8", "LANG": "en_US.UTF-8"}
    assert resolve_language("auto", environ=env) == "pt-BR"
    assert resolve_language("auto", environ={"LC_ALL": "C", "LANG": "pt_BR"}) == "en"


def test_auto_language_variable_first_entry() -> None:
    assert (
        resolve_language("auto", environ={"LANGUAGE": "pt_BR:en"}, getlocale=lambda: (None, None)) == "pt-BR"
    )
    assert resolve_language("auto", environ={"LANGUAGE": "en:pt_BR"}, getlocale=lambda: (None, None)) == "en"


def test_auto_falls_back_to_getlocale() -> None:
    assert resolve_language("auto", environ={}, getlocale=lambda: ("pt_BR", "UTF-8")) == "pt-BR"
    assert resolve_language("auto", environ={}, getlocale=lambda: (None, None)) == "en"


def test_auto_getlocale_raising_gives_en() -> None:
    def boom() -> tuple[str | None, str | None]:
        raise ValueError("bad locale")

    assert resolve_language("auto", environ={}, getlocale=boom) == "en"


def test_never_uses_getdefaultlocale() -> None:
    import inspect

    from feedhelm_mcp.i18n import language

    assert "getdefaultlocale" not in inspect.getsource(language)
