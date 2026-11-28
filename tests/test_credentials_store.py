"""Credential store: keychain and .env targets, file modes, failure statuses, no value leaks."""

import logging
import os
import stat
import sys
from pathlib import Path

import keyring
import keyring.backend
import keyring.errors
import pytest
from dotenv import dotenv_values
from pydantic import SecretStr

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.credentials.store import StoreResult, default_env_file, store_secret

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


class _Raising(keyring.backend.KeyringBackend):
    priority = 1  # type: ignore[assignment]
    error: Exception = keyring.errors.KeyringError("boom")

    def get_password(self, service: str, username: str) -> str | None:
        return None

    def set_password(self, service: str, username: str, password: str) -> None:
        raise self.error

    def delete_password(self, service: str, username: str) -> None:
        raise self.error


def _failing(error: Exception) -> _Raising:
    backend = _Raising()
    backend.error = error
    return backend


def test_keychain_target_writes_keychain_only(tmp_path: Path, canary: str):
    env_file = tmp_path / "cfg" / ".env"
    result = store_secret("access_token", SecretStr(canary), target="keychain", env_file=env_file)
    assert result == StoreResult(target="keychain", fell_back=False, failure=None, env_file_name=None)
    assert keyring.get_password("feedhelm", "access_token") == canary
    assert not env_file.exists() and not env_file.parent.exists()


def test_auto_prefers_keychain(tmp_path: Path, canary: str):
    result = store_secret("access_token", SecretStr(canary), target=None, env_file=tmp_path / ".env")
    assert result.target == "keychain" and result.fell_back is False


def test_auto_falls_back_to_file_without_backend(tmp_path: Path, canary: str):
    from keyring.backends.fail import Keyring as FailKeyring

    keyring.set_keyring(FailKeyring())
    env_file = tmp_path / ".env"
    result = store_secret("access_token", SecretStr(canary), target=None, env_file=env_file)
    assert result.target == "file" and result.fell_back is True and result.failure == "no_backend"
    assert result.env_file_name == ".env"
    assert dotenv_values(env_file)["FEEDHELM_ACCESS_TOKEN"] == canary


@pytest.mark.parametrize(
    ("error", "failure"),
    [
        (keyring.errors.NoKeyringError("x"), "no_backend"),
        (keyring.errors.PasswordSetError("x"), "error"),
        (keyring.errors.KeyringLocked("x"), "locked"),
        (keyring.errors.KeyringError("x"), "error"),
    ],
)
def test_explicit_keychain_failure_writes_nothing(
    tmp_path: Path, canary: str, error: Exception, failure: str
):
    keyring.set_keyring(_failing(error))
    env_file = tmp_path / ".env"
    result = store_secret("access_token", SecretStr(canary), target="keychain", env_file=env_file)
    assert result.target is None and result.failure == failure and result.fell_back is False
    assert not env_file.exists()
    assert canary not in result.model_dump_json()


def test_keyring_not_installed_falls_back(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, canary: str):
    monkeypatch.setitem(sys.modules, "keyring", None)
    result = store_secret("access_token", SecretStr(canary), target=None, env_file=tmp_path / ".env")
    assert result.target == "file" and result.fell_back is True and result.failure == "not_installed"


@posix_only
def test_file_target_creates_parent_0700_and_file_0600(tmp_path: Path, canary: str):
    env_file = tmp_path / "newdir" / ".env"
    result = store_secret("access_token", SecretStr(canary), target="file", env_file=env_file)
    assert result.target == "file" and result.failure is None and result.fell_back is False
    assert _mode(env_file.parent) == 0o700 and _mode(env_file) == 0o600
    assert dotenv_values(env_file)["FEEDHELM_ACCESS_TOKEN"] == canary
    assert keyring.get_password("feedhelm", "access_token") is None


@posix_only
def test_existing_file_keeps_other_keys_and_becomes_0600(tmp_path: Path, canary: str):
    env_file = tmp_path / ".env"
    env_file.write_text("FEEDHELM_APP_ID=111\nOTHER=keep\n", encoding="utf-8")
    os.chmod(env_file, 0o644)
    store_secret("access_token", SecretStr(canary), target="file", env_file=env_file)
    values = dotenv_values(env_file)
    assert values["OTHER"] == "keep" and values["FEEDHELM_APP_ID"] == "111"
    assert values["FEEDHELM_ACCESS_TOKEN"] == canary
    assert _mode(env_file) == 0o600


def test_rewrite_replaces_value(tmp_path: Path, canary: str):
    env_file = tmp_path / ".env"
    store_secret("access_token", SecretStr("OLD-" + canary), target="file", env_file=env_file)
    store_secret("access_token", SecretStr(canary), target="file", env_file=env_file)
    assert dotenv_values(env_file)["FEEDHELM_ACCESS_TOKEN"] == canary


@pytest.mark.parametrize("value", ["abc\\def12345", "it's-a-value-1234", "mix\\'ed\"1234567"])
def test_special_characters_round_trip(tmp_path: Path, value: str):
    env_file = tmp_path / ".env"
    store_secret("access_token", SecretStr(value), target="file", env_file=env_file)
    assert dotenv_values(env_file)["FEEDHELM_ACCESS_TOKEN"] == value


def test_app_secret_names(tmp_path: Path, canary: str):
    store_secret("app_secret", SecretStr(canary), target="keychain", env_file=tmp_path / ".env")
    assert keyring.get_password("feedhelm", "app_secret") == canary
    store_secret("app_secret", SecretStr(canary), target="file", env_file=tmp_path / ".env")
    assert dotenv_values(tmp_path / ".env")["FEEDHELM_APP_SECRET"] == canary


def test_default_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    explicit = tmp_path / "x.env"
    assert default_env_file(load_settings(env_file=explicit)) == explicit
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg2"))
    assert default_env_file(load_settings()) == tmp_path / "xdg2" / "feedhelm" / ".env"


def test_value_never_logged(tmp_path: Path, canary: str, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.DEBUG)
    store_secret("access_token", SecretStr(canary), target="keychain", env_file=tmp_path / ".env")
    store_secret("access_token", SecretStr(canary), target="file", env_file=tmp_path / ".env")
    assert canary not in caplog.text
