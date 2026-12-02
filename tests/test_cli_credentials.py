"""`credentials set`: hidden prompt only on a terminal, safe storage, shadowing warnings, no leaks."""

import getpass
import logging
import os
import stat
import sys
import warnings
from pathlib import Path

import keyring
import pytest
from dotenv import dotenv_values

from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.i18n.catalog import KEY_PATTERN
from tests.test_credentials_store import _failing


class _Tty:
    def isatty(self) -> bool:
        return True


class _Pipe:
    def isatty(self) -> bool:
        return False


@pytest.fixture
def terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", _Tty())


def _answer(monkeypatch: pytest.MonkeyPatch, value: str) -> list[str]:
    asked: list[str] = []

    def fake(prompt: str = "") -> str:
        asked.append(prompt)
        return value

    monkeypatch.setattr(getpass, "getpass", fake)
    return asked


def _no_leaks(capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture, *secrets: str) -> str:
    out, err = capsys.readouterr()
    for secret in secrets:
        assert secret not in out and secret not in err and secret not in caplog.text
        assert secret[:6] not in out and secret[:6] not in err
    for line in (out + err).splitlines():
        assert not KEY_PATTERN.match(line.strip())
    return out + err


def _set(*extra: str, which: str = "token", env_file: Path | None = None, lang: str = "en") -> int:
    args = ["credentials", "set", which, "--lang", lang, *extra]
    if env_file is not None:
        args += ["--env-file", str(env_file)]
    return cli_main.main(args)


def test_saves_to_keychain_and_never_shows_value(
    terminal, monkeypatch, tmp_path, capsys, caplog, meta_like_canary
):
    caplog.set_level(logging.DEBUG)
    _answer(monkeypatch, meta_like_canary)
    assert _set(env_file=tmp_path / ".env") == 0
    assert keyring.get_password("feedhelm", "access_token") == meta_like_canary
    text = _no_leaks(capsys, caplog, meta_like_canary)
    assert "keychain" in text and "feedhelm verify" in text
    assert "Active source: system keychain" in text


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_store_file_is_private_and_names_file_only(
    terminal, monkeypatch, tmp_path, capsys, caplog, meta_like_canary
):
    _answer(monkeypatch, meta_like_canary)
    env_file = tmp_path / "sub" / ".env"
    assert _set("--store", "file", env_file=env_file) == 0
    assert stat.S_IMODE(os.stat(env_file).st_mode) == 0o600
    assert dotenv_values(env_file)["FEEDHELM_ACCESS_TOKEN"] == meta_like_canary
    text = _no_leaks(capsys, caplog, meta_like_canary)
    assert ".env" in text and str(tmp_path) not in text
    assert keyring.get_password("feedhelm", "access_token") is None


def test_app_secret_target(terminal, monkeypatch, tmp_path, capsys, caplog, canary):
    _answer(monkeypatch, canary)
    assert _set(which="app-secret", env_file=tmp_path / ".env") == 0
    assert keyring.get_password("feedhelm", "app_secret") == canary
    _no_leaks(capsys, caplog, canary)
    assert _set("--store", "file", which="app-secret", env_file=tmp_path / ".env") == 0
    assert dotenv_values(tmp_path / ".env")["FEEDHELM_APP_SECRET"] == canary


def test_no_terminal_refuses_and_never_asks(monkeypatch, tmp_path, capsys, caplog, canary):
    monkeypatch.setattr(sys, "stdin", _Pipe())
    asked = _answer(monkeypatch, canary)
    assert _set(env_file=tmp_path / ".env") == 1
    assert asked == []
    text = _no_leaks(capsys, caplog, canary)
    assert "own terminal" in text
    assert keyring.get_password("feedhelm", "access_token") is None


def test_echo_warning_refuses(terminal, monkeypatch, tmp_path, capsys, caplog, canary):
    def echoing(prompt: str = "") -> str:
        warnings.warn("echo", getpass.GetPassWarning, stacklevel=1)
        return canary

    monkeypatch.setattr(getpass, "getpass", echoing)
    assert _set(env_file=tmp_path / ".env") == 1
    text = _no_leaks(capsys, caplog, canary)
    assert "own terminal" in text
    assert keyring.get_password("feedhelm", "access_token") is None


@pytest.mark.parametrize("error", [EOFError, KeyboardInterrupt])
def test_cancel(terminal, monkeypatch, tmp_path, capsys, error):
    def cancelled(prompt: str = "") -> str:
        raise error

    monkeypatch.setattr(getpass, "getpass", cancelled)
    assert _set(env_file=tmp_path / ".env") == 1
    out, err = capsys.readouterr()
    assert "nothing was saved" in out + err
    assert keyring.get_password("feedhelm", "access_token") is None


@pytest.mark.parametrize(
    ("raw", "phrase"),
    [("", "empty"), ("abc def 12345", "spaces"), ("short1", "too short")],
)
def test_invalid_input(terminal, monkeypatch, tmp_path, capsys, caplog, raw, phrase):
    _answer(monkeypatch, raw)
    assert _set(env_file=tmp_path / ".env") == 1
    text = _no_leaks(capsys, caplog)
    assert phrase in text
    assert "abc def 12345" not in text
    assert keyring.get_password("feedhelm", "access_token") is None


def test_env_variable_shadowing_warns(
    terminal, monkeypatch, tmp_path, capsys, caplog, canary, meta_like_canary
):
    monkeypatch.setenv("FEEDHELM_ACCESS_TOKEN", "OLD-" + canary)
    _answer(monkeypatch, meta_like_canary)
    assert _set(env_file=tmp_path / ".env") == 0
    text = _no_leaks(capsys, caplog, canary, meta_like_canary)
    assert "FEEDHELM_ACCESS_TOKEN" in text and "still" in text
    assert "Active source: environment variable" in text


def test_keychain_shadowing_when_saving_to_file(
    terminal, monkeypatch, tmp_path, capsys, caplog, canary, meta_like_canary
):
    keyring.set_password("feedhelm", "access_token", "OLD-" + canary)
    _answer(monkeypatch, meta_like_canary)
    assert _set("--store", "file", env_file=tmp_path / ".env") == 0
    text = _no_leaks(capsys, caplog, canary, meta_like_canary)
    assert "keychain" in text and "--store keychain" in text
    assert "Active source: system keychain" in text


def test_active_source_is_file_when_nothing_shadows(
    terminal, monkeypatch, tmp_path, capsys, caplog, meta_like_canary
):
    _answer(monkeypatch, meta_like_canary)
    assert _set("--store", "file", env_file=tmp_path / ".env") == 0
    assert "Active source: .env file" in _no_leaks(capsys, caplog, meta_like_canary)


def test_failing_keychain_suggests_file(terminal, monkeypatch, tmp_path, capsys, caplog, canary):
    keyring.set_keyring(_failing(keyring.errors.KeyringError("x")))
    _answer(monkeypatch, canary)
    env_file = tmp_path / ".env"
    assert _set("--store", "keychain", env_file=env_file) == 1
    text = _no_leaks(capsys, caplog, canary)
    assert "--store file" in text
    assert not env_file.exists()


def test_auto_falls_back_with_notice(terminal, monkeypatch, tmp_path, capsys, caplog, canary):
    from keyring.backends.fail import Keyring as FailKeyring

    keyring.set_keyring(FailKeyring())
    _answer(monkeypatch, canary)
    env_file = tmp_path / ".env"
    assert _set(env_file=env_file) == 0
    text = _no_leaks(capsys, caplog, canary)
    assert "instead" in text and dotenv_values(env_file)["FEEDHELM_ACCESS_TOKEN"] == canary


def test_pt_br(terminal, monkeypatch, tmp_path, capsys, caplog, meta_like_canary):
    _answer(monkeypatch, meta_like_canary)
    assert _set(env_file=tmp_path / ".env", lang="pt-BR") == 0
    text = _no_leaks(capsys, caplog, meta_like_canary)
    assert "chaveiro" in text and "Fonte ativa" in text


def test_invalid_config_exit_2(terminal, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("FEEDHELM_APP_ID", "not-digits")
    assert _set(env_file=tmp_path / ".env") == 2


def test_parser_shape_and_no_value_flags(capsys):
    parser = cli_main.build_parser()
    args = parser.parse_args(["credentials", "set", "app-secret", "--store", "file"])
    assert args.which == "app-secret" and args.store == "file"
    with pytest.raises(SystemExit):
        parser.parse_args(["credentials", "set", "password"])
    with pytest.raises(SystemExit):
        parser.parse_args(["credentials", "set", "token", "--value", "x"])
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["credentials", "set", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "token" in out and "app-secret" in out


BUCKET_WHICH = {
    "s3-access-key-id": ("s3_access_key_id", "FEEDHELM_S3_ACCESS_KEY_ID"),
    "s3-secret-access-key": ("s3_secret_access_key", "FEEDHELM_S3_SECRET_ACCESS_KEY"),
    "s3-endpoint": ("s3_endpoint", "FEEDHELM_S3_ENDPOINT"),
    "s3-bucket": ("s3_bucket", "FEEDHELM_S3_BUCKET"),
    "media-base-url": ("media_public_base_url", "FEEDHELM_MEDIA_PUBLIC_BASE_URL"),
}


@pytest.mark.parametrize("which", sorted(BUCKET_WHICH))
@pytest.mark.parametrize("lang", ["en", "pt-BR"])
def test_bucket_secret_hidden_prompt_keychain_and_file(
    terminal, monkeypatch, tmp_path, capsys, caplog, canary, which, lang
):
    name, var = BUCKET_WHICH[which]
    asked = _answer(monkeypatch, canary)
    assert _set("--any-provider", which=which, env_file=tmp_path / ".env", lang=lang) == 0
    assert keyring.get_password("feedhelm", name) == canary
    assert asked and canary not in asked[0]
    _no_leaks(capsys, caplog, canary)
    assert _set("--store", "file", "--any-provider", which=which, env_file=tmp_path / ".env", lang=lang) == 0
    assert dotenv_values(tmp_path / ".env")[var] == canary
    _no_leaks(capsys, caplog, canary)


def test_short_bucket_name_is_accepted_and_never_printed(terminal, monkeypatch, tmp_path, capsys, caplog):
    _answer(monkeypatch, "vids")
    assert _set(which="s3-bucket", env_file=tmp_path / ".env") == 0
    assert keyring.get_password("feedhelm", "s3_bucket") == "vids"
    out, err = capsys.readouterr()
    assert "vids" not in out and "vids" not in err and "vids" not in caplog.text


def test_short_value_still_refused_for_keys(terminal, monkeypatch, tmp_path, capsys):
    _answer(monkeypatch, "short")
    assert _set(which="s3-secret-access-key", env_file=tmp_path / ".env") == 1
    assert keyring.get_password("feedhelm", "s3_secret_access_key") is None


def test_bucket_choices_are_parsed():
    parser = cli_main.build_parser()
    for which in BUCKET_WHICH:
        assert parser.parse_args(["credentials", "set", which]).which == which


def test_token_and_app_secret_regression_choices():
    parser = cli_main.build_parser()
    assert parser.parse_args(["credentials", "set", "token"]).which == "token"
    assert parser.parse_args(["credentials", "set", "app-secret"]).which == "app-secret"


HEX32 = "0123456789abcdef" * 2
HEX64 = "fedcba9876543210" * 4


@pytest.mark.parametrize(
    ("which", "name", "value"),
    [
        ("s3-access-key-id", "s3_access_key_id", HEX32),
        ("s3-secret-access-key", "s3_secret_access_key", HEX64),
    ],
)
def test_r2_key_with_right_shape_is_saved(
    terminal, monkeypatch, tmp_path, capsys, caplog, which, name, value
):
    _answer(monkeypatch, value)
    assert _set(which=which, env_file=tmp_path / ".env") == 0
    assert keyring.get_password("feedhelm", name) == value
    _no_leaks(capsys, caplog, value)


@pytest.mark.parametrize(
    ("which", "name", "value", "count"),
    [
        ("s3-access-key-id", "s3_access_key_id", HEX64, "32"),
        ("s3-secret-access-key", "s3_secret_access_key", HEX32, "64"),
        ("s3-access-key-id", "s3_access_key_id", "z" * 32, "32"),
    ],
)
def test_r2_key_with_wrong_shape_saves_nothing(
    terminal, monkeypatch, tmp_path, capsys, caplog, which, name, value, count
):
    _answer(monkeypatch, value)
    assert _set(which=which, env_file=tmp_path / ".env") == 1
    assert keyring.get_password("feedhelm", name) is None
    text = _no_leaks(capsys, caplog, value)
    assert f"expected {count} hexadecimal characters" in text and "--any-provider" in text


@pytest.mark.parametrize("value", ["cfat_" + "A1b2" * 10, "A1b2C3d4-" * 4 + "Zz9y"])
def test_token_value_is_named_as_such(terminal, monkeypatch, tmp_path, capsys, caplog, value):
    _answer(monkeypatch, value)
    assert _set(which="s3-secret-access-key", env_file=tmp_path / ".env") == 1
    assert keyring.get_password("feedhelm", "s3_secret_access_key") is None
    assert "Token value" in _no_leaks(capsys, caplog, value)


def test_any_provider_flag_lets_other_shapes_through(terminal, monkeypatch, tmp_path, capsys, caplog):
    other = "AKIA" + "Q7" * 8
    _answer(monkeypatch, other)
    assert _set("--any-provider", which="s3-access-key-id", env_file=tmp_path / ".env") == 0
    assert keyring.get_password("feedhelm", "s3_access_key_id") == other
    _no_leaks(capsys, caplog, other)


def test_shape_refusal_in_portuguese(terminal, monkeypatch, tmp_path, capsys, caplog):
    _answer(monkeypatch, HEX32)
    assert _set(which="s3-secret-access-key", env_file=tmp_path / ".env", lang="pt-BR") == 1
    assert "64 caracteres hexadecimais" in _no_leaks(capsys, caplog, HEX32)
