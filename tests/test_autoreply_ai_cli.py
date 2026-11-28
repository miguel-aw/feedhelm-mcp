"""enable-ai and disable-ai: a real terminal, a typed phrase, never --yes; draft by default (AUTO-10)."""

from pathlib import Path

import pytest

from feedhelm_mcp.autoreply.paths import autoreply_dir
from feedhelm_mcp.autoreply.state_keys import KEY_AI_MODE, KEY_AI_OPTIN_AT
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import KEY_PATTERN, t
from tests.fakes.autoreply_cli import CliEnv, files_under, make_env, open_store, run


def _out(capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


def _on(monkeypatch: pytest.MonkeyPatch, env: CliEnv) -> None:
    _, go = run(monkeypatch, env, "enable", "--yes", tty=False)
    assert go() == 0


def _stored() -> tuple[str | None, str | None]:
    store = open_store()
    try:
        return store.kv_get(KEY_AI_OPTIN_AT), store.kv_get(KEY_AI_MODE)
    finally:
        store.close()


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> CliEnv:
    made = make_env(monkeypatch, tmp_path, ai=True)
    _on(monkeypatch, made)
    return made


DRAFT = t("autoreply.ai.phrase_draft", "en")
SEND = t("autoreply.ai.phrase_send", "en")


def test_the_exact_phrase_turns_on_draft_mode_and_shows_the_honest_risk(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    terminal, go = run(monkeypatch, env, "enable-ai", answers=[DRAFT, ""])
    assert go() == 0
    assert terminal.asked == 2
    assert _stored()[1] == "draft" and _stored()[0] is not None
    text = _out(capsys)
    assert t("autoreply.ai.risk", "en") in text and "injection-proof" in text
    assert t("autoreply.ai.enabled_draft", "en") in text


def test_send_mode_needs_its_own_second_phrase(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    _, go = run(monkeypatch, env, "enable-ai", answers=[DRAFT, SEND])
    assert go() == 0
    assert _stored()[1] == "send"
    assert t("autoreply.ai.enabled_send", "en") in _out(capsys)


@pytest.mark.parametrize(
    "answers", [["yes"], [""], ["i understand the risk"], [DRAFT, "yes"], [DRAFT, DRAFT]]
)
def test_a_wrong_phrase_stores_nothing(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str], answers: list[str]
) -> None:
    capsys.readouterr()
    _, go = run(monkeypatch, env, "enable-ai", answers=answers)
    assert go() == 1
    assert _stored() == (None, None)
    assert t("autoreply.ai.wrong_phrase", "en") in _out(capsys)


def test_yes_is_refused_even_with_the_right_words_nearby(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    terminal, go = run(monkeypatch, env, "enable-ai", "--yes", answers=[DRAFT, SEND])
    assert go() == 1
    assert terminal.asked == 0 and _stored() == (None, None)
    assert t("autoreply.ai.refused_yes", "en") in _out(capsys)


def test_no_terminal_is_refused(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    terminal, go = run(monkeypatch, env, "enable-ai", tty=False)
    assert go() == 1
    assert terminal.asked == 0 and _stored() == (None, None)
    assert t("autoreply.ai.refused_terminal", "en") in _out(capsys)


def test_without_the_config_capability_it_explains_and_stores_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    plain = make_env(monkeypatch, tmp_path)  # no auto_reply_ai in the config
    _on(monkeypatch, plain)
    capsys.readouterr()
    terminal, go = run(monkeypatch, plain, "enable-ai", answers=[DRAFT, ""])
    assert go() == 1
    assert terminal.asked == 0 and _stored() == (None, None)
    assert t("autoreply.ai.needs_capability", "en") in _out(capsys)


def test_without_a_program_to_run_it_explains_and_stores_nothing(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    env.config_file.write_text(
        'write_capabilities = ["comments"]\nautoreply_capabilities = ["auto_reply_ai"]\n', encoding="utf-8"
    )
    capsys.readouterr()
    _, go = run(monkeypatch, env, "enable-ai", answers=[DRAFT, ""])
    assert go() == 1
    assert _stored() == (None, None)
    assert t("autoreply.ai.needs_command", "en") in _out(capsys)


def test_when_tier1_is_off_it_asks_for_that_first_and_creates_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fresh = make_env(monkeypatch, tmp_path, ai=True)
    before = files_under(state_dir().parent)
    _, go = run(monkeypatch, fresh, "enable-ai", answers=[DRAFT, ""])
    assert go() == 1
    assert t("autoreply.ai.needs_enable", "en") in _out(capsys)
    assert files_under(state_dir().parent) == before and not autoreply_dir(state_dir()).exists()


def test_disable_ai_removes_both_rows_at_once_without_asking(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _, go = run(monkeypatch, env, "enable-ai", answers=[DRAFT, SEND])
    assert go() == 0
    capsys.readouterr()
    terminal, go = run(monkeypatch, env, "disable-ai")
    assert go() == 0
    assert terminal.asked == 0 and _stored() == (None, None)
    assert t("autoreply.ai.disabled", "en") in _out(capsys)


def test_status_shows_the_mode(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _, go = run(monkeypatch, env, "enable-ai", answers=[DRAFT, SEND])
    go()
    capsys.readouterr()
    _, go = run(monkeypatch, env, "status")
    assert go() == 0
    assert t("autoreply.cli.status.ai_send", "en") in _out(capsys)


def test_pt_br_uses_the_pt_br_phrases(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    _, go = run(
        monkeypatch, env, "enable-ai", answers=[t("autoreply.ai.phrase_draft", "pt-BR"), ""], lang="pt-BR"
    )
    assert go() == 0
    out = _out(capsys)
    assert t("autoreply.ai.enabled_draft", "pt-BR") in out
    assert not [line for line in out.splitlines() if KEY_PATTERN.match(line.strip())]
