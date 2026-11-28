"""When no token is found AND the keyring package is not importable, say so (plain EN and pt-BR)."""

import pytest

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.credentials.keyring_hint import keyring_importable, token_missing_key
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.services.doctor import check_access_token
from feedhelm_mcp.tools.status import status_specs


def test_keyring_importable_follows_find_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    assert keyring_importable() is False
    monkeypatch.setattr("importlib.util.find_spec", lambda name: object())
    assert keyring_importable() is True


def test_missing_key_picks_the_keyring_variant() -> None:
    assert token_missing_key(keyring_ok=True) == "fix.token_missing"
    assert token_missing_key(keyring_ok=False) == "fix.token_missing_no_keyring"


@pytest.mark.parametrize("lang", ["en", "pt-BR"])
def test_hint_text_names_the_fix(lang: str) -> None:
    text = t("fix.token_missing_no_keyring", lang)  # type: ignore[arg-type]
    assert "keyring" in text and "--with keyring" in text


def test_doctor_uses_the_hint_only_when_keyring_is_not_installed() -> None:
    from tests.test_doctor_checks import _presence

    assert check_access_token(None, _presence(), "not_installed").fix_key == "fix.token_missing_no_keyring"
    assert check_access_token(None, _presence(), "no_backend").fix_key == "fix.token_missing"
    assert check_access_token(None, _presence(), "available").fix_key == "fix.token_missing"


async def test_server_status_hint_when_no_token_and_no_keyring() -> None:
    spec = status_specs(
        load_settings(), token_source=None, version="0.1.0", lang="pt-BR", keyring_ok=lambda: False
    )[0]
    result = await spec.fn()
    assert result.hint == t("fix.token_missing_no_keyring", "pt-BR")


async def test_server_status_no_hint_otherwise() -> None:
    for source, ok in ((None, True), ("env", False)):
        spec = status_specs(
            load_settings(), token_source=source, version="0.1.0", keyring_ok=lambda ok=ok: ok
        )[0]
        assert (await spec.fn()).hint is None
