"""Credential provider chain: env, then keychain, then .env."""

import logging
import sys

import keyring
import keyring.backend
import keyring.backends.fail
import keyring.errors
import pytest
from pydantic import SecretStr

from feedhelm_mcp.credentials.provider import (
    ACCESS_TOKEN_ENV,
    KEYRING_SERVICE,
    KEYRING_USERNAME,
    CredentialProvider,
)
from feedhelm_mcp.redact.redactor import Redactor
from tests.fakes.keyring_memory import InMemoryKeyring


def _provider(tmp_path, *, env=None, env_file=None, redactor=None):
    return CredentialProvider(
        redactor or Redactor(), env_file=env_file, environ=env if env is not None else {}
    )


def _write_env(tmp_path, value):
    path = tmp_path / "t.env"
    path.write_text(f"{ACCESS_TOKEN_ENV}={value}\n", encoding="utf-8")
    return path


def _set_keyring(value):
    keyring.get_keyring().set_password(KEYRING_SERVICE, KEYRING_USERNAME, value)


def test_constants():
    assert ACCESS_TOKEN_ENV == "FEEDHELM_ACCESS_TOKEN"
    assert KEYRING_SERVICE == "feedhelm"
    assert KEYRING_USERNAME == "access_token"


def test_env_only(tmp_path, canary):
    lookup = _provider(tmp_path, env={ACCESS_TOKEN_ENV: canary}).get_token()
    assert lookup is not None
    assert lookup.source == "env"
    assert lookup.value.get_secret_value() == canary


def test_keyring_only(tmp_path, canary):
    _set_keyring(canary)
    lookup = _provider(tmp_path).get_token()
    assert lookup is not None
    assert lookup.source == "keyring"
    assert lookup.value.get_secret_value() == canary


def test_dotenv_only(tmp_path, canary):
    lookup = _provider(tmp_path, env_file=_write_env(tmp_path, canary)).get_token()
    assert lookup is not None
    assert lookup.source == "dotenv"
    assert lookup.value.get_secret_value() == canary


def test_priority_env_then_keyring_then_dotenv(tmp_path, canary):
    c_env, c_key, c_file = canary + "-env", canary + "-key", canary + "-file"
    _set_keyring(c_key)
    env_file = _write_env(tmp_path, c_file)
    with_env = _provider(tmp_path, env={ACCESS_TOKEN_ENV: c_env}, env_file=env_file).get_token()
    assert with_env is not None and with_env.value.get_secret_value() == c_env
    without_env = _provider(tmp_path, env_file=env_file).get_token()
    assert without_env is not None and without_env.value.get_secret_value() == c_key


@pytest.mark.parametrize("blank", ["", "   ", "\t "])
def test_blank_values_are_missing(tmp_path, blank, canary):
    _set_keyring(blank)
    env_file = _write_env(tmp_path, canary)
    lookup = _provider(tmp_path, env={ACCESS_TOKEN_ENV: blank}, env_file=env_file).get_token()
    assert lookup is not None
    assert lookup.source == "dotenv"


def test_whitespace_is_stripped(tmp_path, canary):
    lookup = _provider(tmp_path, env={ACCESS_TOKEN_ENV: f"  {canary}\n"}).get_token()
    assert lookup is not None
    assert lookup.value.get_secret_value() == canary


def test_nothing_anywhere_returns_none(tmp_path):
    assert _provider(tmp_path).get_token() is None


def test_missing_env_file_is_skipped(tmp_path):
    assert _provider(tmp_path, env_file=None).get_token() is None
    assert _provider(tmp_path, env_file=tmp_path / "nope.env").get_token() is None


def test_keyring_not_consulted_when_env_has_token(tmp_path, canary):
    calls = []

    class Spy(InMemoryKeyring):
        def get_password(self, service, username):
            calls.append((service, username))
            return super().get_password(service, username)

    keyring.set_keyring(Spy())
    provider = _provider(tmp_path, env={ACCESS_TOKEN_ENV: canary})
    assert provider.get_token() is not None
    assert calls == []
    assert provider.keyring_status == "not_checked"


def test_hit_registers_with_redactor(tmp_path, canary):
    redactor = Redactor()
    _provider(tmp_path, env={ACCESS_TOKEN_ENV: canary}, redactor=redactor).get_token()
    assert canary not in redactor.scrub(f"t={canary}")


def test_keyring_and_dotenv_hits_register(tmp_path, canary):
    redactor = Redactor()
    _set_keyring(canary)
    _provider(tmp_path, redactor=redactor).get_token()
    assert canary not in redactor.scrub(canary)
    other = canary + "-f"
    redactor2 = Redactor()
    _provider(tmp_path, env_file=_write_env(tmp_path, other), redactor=redactor2).get_token()
    assert other not in redactor2.scrub(other)


def test_lookup_never_shows_the_secret(tmp_path, canary):
    lookup = _provider(tmp_path, env={ACCESS_TOKEN_ENV: canary}).get_token()
    assert lookup is not None
    assert isinstance(lookup.value, SecretStr)
    for text in (repr(lookup), str(lookup), str(lookup.value), repr(lookup.value), lookup.model_dump_json()):
        assert canary not in text
        assert "**" in text or text == str(lookup)


def test_provider_has_no_plain_attribute_with_the_token(tmp_path, canary):
    _set_keyring(canary)
    provider = _provider(tmp_path)
    provider.get_token()
    assert all(value != canary for value in vars(provider).values())


# --- keychain failure modes ---


class _RaisingBackend(keyring.backend.KeyringBackend):
    priority = 1  # type: ignore[assignment]
    exc: Exception = RuntimeError("unset")

    def get_password(self, service, username):
        raise self.exc

    def set_password(self, service, username, password):
        raise self.exc

    def delete_password(self, service, username):
        raise self.exc


def _raising(exc: Exception) -> _RaisingBackend:
    backend = _RaisingBackend()
    backend.exc = exc
    return backend


def test_keyring_package_missing(tmp_path, canary, monkeypatch):
    monkeypatch.setitem(sys.modules, "keyring", None)
    provider = _provider(tmp_path, env_file=_write_env(tmp_path, canary))
    lookup = provider.get_token()
    assert lookup is not None and lookup.source == "dotenv"
    assert provider.keyring_status == "not_installed"


def test_no_keyring_backend(tmp_path, canary):
    keyring.set_keyring(keyring.backends.fail.Keyring())
    provider = _provider(tmp_path, env_file=_write_env(tmp_path, canary))
    lookup = provider.get_token()
    assert lookup is not None and lookup.source == "dotenv"
    assert provider.keyring_status == "no_backend"


def test_keyring_error_degrades_without_leak(tmp_path, canary, caplog):
    keyring.set_keyring(_raising(keyring.errors.KeyringError("boom " + canary)))
    other = canary + "-f"
    provider = _provider(tmp_path, env_file=_write_env(tmp_path, other))
    with caplog.at_level(logging.DEBUG):
        lookup = provider.get_token()
    assert lookup is not None and lookup.source == "dotenv"
    assert provider.keyring_status == "error"
    assert canary not in caplog.text
    assert canary not in provider.keyring_status


def test_unexpected_exception_propagates(tmp_path):
    keyring.set_keyring(_raising(TypeError("bug")))
    with pytest.raises(TypeError):
        _provider(tmp_path).get_token()


def test_keyring_status_available_on_success(tmp_path, canary):
    _set_keyring(canary)
    provider = _provider(tmp_path)
    provider.get_token()
    assert provider.keyring_status == "available"
