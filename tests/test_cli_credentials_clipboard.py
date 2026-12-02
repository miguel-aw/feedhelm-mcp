"""`credentials set --from-clipboard`: the value goes clipboard -> store, never to the screen."""

import logging
import sys
from pathlib import Path

import keyring
import pytest
from dotenv import dotenv_values

from feedhelm_mcp.cli import clipboard as clip
from feedhelm_mcp.cli import credentials as cmd
from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.i18n.catalog import MESSAGES
from tests.fakes.clipboard import FakeClipboard


@pytest.fixture
def board(monkeypatch: pytest.MonkeyPatch):
    def install(content: str, platform: str = "darwin", **kw) -> FakeClipboard:
        fake = FakeClipboard(content, **kw)
        monkeypatch.setattr(cmd, "make_clipboard_runner", lambda: fake)
        monkeypatch.setattr(cmd, "clipboard_platform", lambda: platform)
        return fake

    return install


def _run(tmp_path: Path, which: str = "token", *extra: str, lang: str = "en") -> int:
    return cli_main.main(
        [
            "credentials",
            "set",
            which,
            "--from-clipboard",
            "--lang",
            lang,
            "--env-file",
            str(tmp_path / ".env"),
            *extra,
        ]
    )


def _all_text(capsys, caplog) -> str:
    out, err = capsys.readouterr()
    return out + err + caplog.text


def test_saves_clears_and_never_shows(board, tmp_path, capsys, caplog, meta_like_canary):
    caplog.set_level(logging.DEBUG)
    fake = board(meta_like_canary + "\n")
    assert _run(tmp_path) == 0
    assert keyring.get_password("feedhelm", "access_token") == meta_like_canary
    assert fake.content == ""
    text = _all_text(capsys, caplog)
    assert "Saved to the system keychain." in text and "The clipboard was cleared." in text
    assert meta_like_canary not in text and meta_like_canary[:6] not in text


def test_pt_br_message(board, tmp_path, capsys, caplog, meta_like_canary):
    board(meta_like_canary)
    assert _run(tmp_path, lang="pt-BR") == 0
    text = _all_text(capsys, caplog)
    assert "limpa" in text and meta_like_canary not in text


def test_app_secret_to_file(board, tmp_path, capsys, caplog):
    secret = "0123456789abcdef0123456789abcdef"
    fake = board(secret)
    assert _run(tmp_path, "app-secret", "--store", "file") == 0
    assert dotenv_values(tmp_path / ".env")["FEEDHELM_APP_SECRET"] == secret
    assert fake.content == ""
    assert secret not in _all_text(capsys, caplog)


@pytest.mark.parametrize(
    ("platform", "reader", "clearer"),
    [
        ("darwin", "pbpaste", "pbcopy"),
        ("linux", "wl-paste", "wl-copy"),
        ("win32", "powershell", "powershell"),
    ],
)
def test_platform_commands(board, tmp_path, meta_like_canary, platform, reader, clearer):
    fake = board(meta_like_canary, platform)
    assert _run(tmp_path) == 0
    assert fake.calls[0][0] == reader and fake.calls[-1][0] == clearer
    assert fake.content == ""


def test_linux_falls_back_to_xclip(board, tmp_path, meta_like_canary):
    fake = board(meta_like_canary, "linux", missing=frozenset({"wl-paste", "wl-copy"}))
    assert _run(tmp_path) == 0
    assert [c[0] for c in fake.calls] == ["wl-paste", "xclip", "wl-copy", "xclip"]
    assert fake.content == ""


def test_read_failure_stores_nothing_and_leaves_clipboard(board, tmp_path, capsys, caplog):
    fake = board("whatever-value-here-12345", failing=frozenset({"pbpaste"}))
    assert _run(tmp_path) == 1
    assert keyring.get_password("feedhelm", "access_token") is None
    assert fake.content == "whatever-value-here-12345"
    assert "Nothing was saved" in _all_text(capsys, caplog)


@pytest.mark.parametrize(
    "bad",
    [
        "feedhelm credentials set token",
        "export TOKEN=zzzzzzzzzzzzzzzzzzzzzzzzzzzz",
        "has inner space in the value 1234567",
        "line1abcdefghijklmnop\nline2abcdefghijklmnop",
        "abc123XY",
        "",
        "sudoXXXXXXXXXXXXXXXXXXXXXXXXXXXX",
        "https://example.invalid/path?x=1234567890123456",
        "A" * 3000,
    ],
)
def test_implausible_value_is_rejected_untouched(board, tmp_path, capsys, caplog, bad):
    fake = board(bad)
    assert _run(tmp_path) == 1
    assert keyring.get_password("feedhelm", "access_token") is None
    assert not (tmp_path / ".env").exists()
    assert fake.content == bad
    assert all(c[0] in {"pbpaste"} for c in fake.calls)
    text = _all_text(capsys, caplog)
    assert "untouched" in text
    assert bad.strip() not in text or bad.strip() == ""


def test_store_failure_leaves_clipboard(board, tmp_path, meta_like_canary):
    from keyring.backends.fail import Keyring as FailKeyring

    keyring.set_keyring(FailKeyring())
    fake = board(meta_like_canary)
    assert _run(tmp_path, "token", "--store", "keychain") == 1
    assert fake.content == meta_like_canary


def test_clear_failure_warns_but_succeeds(board, tmp_path, capsys, caplog, meta_like_canary):
    board(meta_like_canary, failing=frozenset({"pbcopy"}))
    assert _run(tmp_path) == 0
    text = _all_text(capsys, caplog)
    assert "could not be cleared" in text and meta_like_canary not in text


def test_canary_not_in_audit_events_or_exceptions(board, tmp_path, capsys, caplog, meta_like_canary):
    caplog.set_level(logging.DEBUG)
    board(meta_like_canary)
    assert _run(tmp_path) == 0
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert meta_like_canary not in path.read_text(errors="ignore")
    assert meta_like_canary not in _all_text(capsys, caplog)


def test_default_stays_hidden_prompt(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "stdin", type("P", (), {"isatty": lambda self: False})())
    assert (
        cli_main.main(["credentials", "set", "token", "--lang", "en", "--env-file", str(tmp_path / ".env")])
        == 1
    )
    assert "own terminal" in "".join(capsys.readouterr())


def test_plausible_unit_bounds():
    assert clip.plausible_secret("access_token", "EAA" + "x" * 40)
    with pytest.raises(clip.ImplausibleSecret):
        clip.plausible_secret("app_secret", "a" * 200)
    assert clip.plausible_secret("media_public_base_url", "https://media.example.invalid/x")


def test_catalog_has_clipboard_keys_in_both_languages():
    keys = [k for k in MESSAGES if k.startswith("creds.clipboard.")]
    assert len(keys) >= 7
    for k in keys:
        assert MESSAGES[k]["en"] and MESSAGES[k]["pt-BR"]


def _rehearse(*extra: str) -> int:
    return cli_main.main(["credentials", "rehearse", "--lang", "en", *extra])


def test_rehearse_accepts_fake_clears_and_saves_nothing(board, tmp_path, capsys, caplog):
    from feedhelm_mcp.cli.rehearsal import FAKE_TOKEN

    fake = board(FAKE_TOKEN + "\n")
    assert _rehearse() == 0
    assert fake.content == ""
    assert keyring.get_password("feedhelm", "access_token") is None
    text = _all_text(capsys, caplog)
    assert "Rehearsal worked" in text and FAKE_TOKEN not in text


def test_rehearse_leaves_a_real_looking_value_untouched(board, capsys, caplog, meta_like_canary):
    fake = board(meta_like_canary)
    assert _rehearse() == 1
    assert fake.content == meta_like_canary
    text = _all_text(capsys, caplog)
    assert "untouched" in text and meta_like_canary not in text


def test_rehearse_page_has_fake_token_and_copy_button(tmp_path, capsys):
    from feedhelm_mcp.cli.rehearsal import FAKE_TOKEN

    page = tmp_path / "page.html"
    assert _rehearse("--write-page", str(page)) == 0
    html = page.read_text(encoding="utf-8")
    assert FAKE_TOKEN in html and "Copy" in html and "http" not in html


def test_skill_teaches_the_blind_handoff():
    from feedhelm_mcp.setup.skill_files import load_skill_files

    files = {k: v.decode("utf-8").lower() for k, v in load_skill_files().items()}
    skill, secrets = (
        files["SKILL.md".lower()] if "skill.md" in files else files["SKILL.md"],
        files["references/secrets.md"],
    )
    for phrase in ("screenshot", "get_page_text", "--from-clipboard", "copiei"):
        assert phrase in skill or phrase in secrets, phrase
    for phrase in (
        "route a",
        "route b",
        "route c",
        "unverified",
        "credentials rehearse",
        "burned",
        'cannot "forget"',
    ):
        assert phrase in secrets, phrase


@pytest.mark.parametrize(
    "bucket",
    ["feedhelm-media-a1b2c3", "feedhelm-media-7x9k", "my-bucket", "abc", "echo-media-1", "curl-assets"],
)
def test_valid_bucket_names_are_accepted_from_clipboard(board, tmp_path, bucket):
    board(bucket + "\n")
    assert _run(tmp_path, "s3-bucket") == 0
    assert keyring.get_password("feedhelm", "s3_bucket") == bucket


@pytest.mark.parametrize(
    "bad",
    [
        "feedhelm doctor",
        "feedhelm-media; rm -rf x",
        "feedhelm-media && ls",
        "$HOME/feedhelm-media",
        "!feedhelm-media",
        "Feedhelm-Media-Upper",
        "feedhelm_media",
        "-feedhelm-media",
        "export FOO=bar",
    ],
)
def test_commands_and_invalid_bucket_names_are_refused(board, tmp_path, bad):
    fake = board(bad + "\n")
    assert _run(tmp_path, "s3-bucket") == 1
    assert keyring.get_password("feedhelm", "s3_bucket") is None
    assert fake.content == bad + "\n"


@pytest.mark.parametrize(
    ("which", "name", "url"),
    [
        ("s3-endpoint", "s3_endpoint", "https://0123abcd.r2.cloudflarestorage.com"),
        ("s3-endpoint", "s3_endpoint", "https://feedhelm-media-x1.0123abcd.r2.cloudflarestorage.com"),
        ("media-base-url", "media_public_base_url", "https://pub-0123abcd.r2.dev"),
        ("media-base-url", "media_public_base_url", "https://media.feedhelm-example.com/base"),
    ],
)
def test_plain_https_addresses_are_accepted(board, tmp_path, which, name, url):
    board(url + "\n")
    assert _run(tmp_path, which) == 0
    assert keyring.get_password("feedhelm", name) == url


@pytest.mark.parametrize(
    "bad",
    [
        "feedhelm credentials set token",
        "https://x.dev; feedhelm doctor",
        "https://a b.dev",
        "curl https://x.dev",
    ],
)
def test_commands_are_refused_for_url_names(board, tmp_path, bad):
    board(bad + "\n")
    assert _run(tmp_path, "media-base-url") == 1
    assert keyring.get_password("feedhelm", "media_public_base_url") is None


def test_token_value_pasted_as_key_is_refused_from_clipboard(board, tmp_path, capsys, caplog):
    value = "cfat_" + "Qw3r" * 10
    fake = board(value + "\n")
    assert _run(tmp_path, "s3-secret-access-key") == 1
    assert keyring.get_password("feedhelm", "s3_secret_access_key") is None
    assert fake.content == value + "\n"
    text = _all_text(capsys, caplog)
    assert "Token value" in text and value not in text


def test_right_shaped_key_from_clipboard_is_saved_and_clipboard_cleared(board, tmp_path):
    value = "0123456789abcdef" * 4
    fake = board(value + "\n")
    assert _run(tmp_path, "s3-secret-access-key") == 0
    assert keyring.get_password("feedhelm", "s3_secret_access_key") == value
    assert fake.content == ""
