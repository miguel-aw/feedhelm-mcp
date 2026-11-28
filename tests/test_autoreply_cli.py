"""`autoreply status | enable | disable | pause | resume | rules`: one consent, plain words."""

from pathlib import Path

import pytest

from feedhelm_mcp.autoreply.killswitch import paused
from feedhelm_mcp.autoreply.paths import autoreply_dir, consent_exists, paused_flag_path
from feedhelm_mcp.autoreply.rules_file import RULES_TEMPLATE_EN, RULES_TEMPLATE_PT
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import KEY_PATTERN, t
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.scheduling.model import RunnerKey
from feedhelm_mcp.scheduling.store import ScheduleStore
from tests.fakes.autoreply_cli import CliEnv, consent_row, files_under, make_env, open_store, run

HOSTILE = "ZZSENTINELZZ"


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> CliEnv:
    return make_env(monkeypatch, tmp_path)


def _out(capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


def _nothing_created(env: CliEnv) -> bool:
    return not autoreply_dir(state_dir()).exists() and not env.rules.exists()


def _enable(monkeypatch: pytest.MonkeyPatch, env: CliEnv, lang: str = "en") -> None:
    _, go = run(monkeypatch, env, "enable", answers=["yes"], lang=lang)
    assert go() == 0


# --- enable ---


def test_enable_with_one_yes_creates_consent_and_the_template(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    terminal, go = run(monkeypatch, env, "enable", answers=["yes"])
    assert go() == 0
    assert terminal.asked == 1
    assert consent_exists(state_dir())
    store = open_store()
    assert consent_row(store) is not None
    assert env.rules.read_text(encoding="utf-8") == RULES_TEMPLATE_EN
    text = _out(capsys)
    assert t("autoreply.cli.enable.done", "en") in text


def test_the_consent_text_is_plain_and_covers_the_promises(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _, go = run(monkeypatch, env, "enable", answers=["no"])
    go()
    text = _out(capsys)
    for fragment in (
        "public",
        "experimental",
        "one live test",
        "2026-11-27",
        "autoreply pause",
        "autoreply remove",
    ):
        assert fragment in text


def test_enable_in_pt_br_writes_the_pt_br_template(monkeypatch: pytest.MonkeyPatch, env: CliEnv) -> None:
    _enable(monkeypatch, env, lang="pt-BR")
    assert env.rules.read_text(encoding="utf-8") == RULES_TEMPLATE_PT


def test_enable_never_overwrites_an_existing_rules_file(monkeypatch: pytest.MonkeyPatch, env: CliEnv) -> None:
    env.rules.parent.mkdir(parents=True, exist_ok=True)
    mine = RULES_TEMPLATE_EN.replace("Thank you, {username}!", "Cheers, {username}!")
    env.rules.write_text(mine, encoding="utf-8")
    _enable(monkeypatch, env)
    assert env.rules.read_text(encoding="utf-8") == mine


@pytest.mark.parametrize("answer", ["", "no", "n", "maybe", "sim sim"])
def test_anything_but_a_clear_yes_creates_nothing(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, answer: str
) -> None:
    _, go = run(monkeypatch, env, "enable", answers=[answer])
    assert go() == 0
    assert _nothing_created(env)


def test_no_terminal_and_no_yes_flag_refuses_and_creates_nothing(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    terminal, go = run(monkeypatch, env, "enable", tty=False)
    assert go() == 1
    assert terminal.asked == 0 and _nothing_created(env)
    assert t("autoreply.cli.needs_terminal", "en") in _out(capsys)


def test_the_yes_flag_is_accepted_without_a_terminal(monkeypatch: pytest.MonkeyPatch, env: CliEnv) -> None:
    _, go = run(monkeypatch, env, "enable", "--yes", tty=False)
    assert go() == 0
    assert consent_exists(state_dir())


@pytest.mark.parametrize(
    ("problem", "key"),
    [
        ({"comments": False}, "autoreply.cli.needs_comments"),
        ({"token": False}, "autoreply.cli.needs_token"),
        ({"helper": False}, "autoreply.cli.needs_helper"),
        ({"platform": "linux"}, "autoreply.cli.needs_helper"),
    ],
)
def test_missing_preconditions_are_explained_and_nothing_is_created(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    problem: dict[str, object],
    key: str,
) -> None:
    broken = make_env(monkeypatch, tmp_path, **problem)  # type: ignore[arg-type]
    terminal, go = run(monkeypatch, broken, "enable", "--yes")
    assert go() == 1
    assert terminal.asked == 0
    assert _nothing_created(broken)
    assert t(key, "en") in _out(capsys)


def test_an_invalid_rules_file_blocks_enabling_without_touching_it(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    env.rules.parent.mkdir(parents=True, exist_ok=True)
    env.rules.write_text("version = 1\n[[rule]]\nid = 'a b'\n", encoding="utf-8")
    before = env.rules.read_text(encoding="utf-8")
    _, go = run(monkeypatch, env, "enable", "--yes")
    assert go() == 1
    assert not autoreply_dir(state_dir()).exists()
    assert env.rules.read_text(encoding="utf-8") == before
    assert t("autoreply.cli.needs_rules", "en") in _out(capsys)


def test_enabling_twice_says_it_is_already_on(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _enable(monkeypatch, env)
    capsys.readouterr()
    _, go = run(monkeypatch, env, "enable", "--yes")
    assert go() == 0
    assert t("autoreply.cli.enable.already_on", "en") in _out(capsys)


# --- status ---


def test_status_with_no_consent_says_off_and_creates_nothing(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    before = files_under(state_dir().parent)
    _, go = run(monkeypatch, env, "status")
    assert go() == 0
    assert t("autoreply.off", "en") in _out(capsys)
    assert files_under(state_dir().parent) == before and _nothing_created(env)


def test_status_shows_state_last_check_and_the_digest(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _enable(monkeypatch, env)
    capsys.readouterr()
    _, go = run(monkeypatch, env, "status")
    assert go() == 0
    text = _out(capsys)
    assert t("autoreply.cli.status.on", "en") in text
    assert t("autoreply.cli.status.never_checked", "en") in text
    assert "0 new comments" in text


def test_status_after_disable_says_off(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _enable(monkeypatch, env)
    _, go = run(monkeypatch, env, "disable")
    assert go() == 0
    capsys.readouterr()
    _, go = run(monkeypatch, env, "status")
    assert go() == 0
    assert t("autoreply.off", "en") in _out(capsys)


# --- disable keeps the data ---


def test_disable_stops_the_loop_but_keeps_rows(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _enable(monkeypatch, env)
    store = open_store()
    store.ingest(
        comment_id="18000000001",
        media_id="17900000001",
        ig_user_id="1784000000",
        username_key="fan",
        text="hello",
        commented_at=999_000.0,
    )
    store.close()
    _, go = run(monkeypatch, env, "disable")
    assert go() == 0
    assert t("autoreply.cli.disable.done", "en") in _out(capsys)
    again = open_store()
    assert again.count_rows() == 1
    assert consent_row(again) is None
    assert paused(state_dir(), again, runner_halted=False)  # the kill switch is closed when consent is gone


def test_disable_when_it_was_never_on_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _, go = run(monkeypatch, env, "disable")
    assert go() == 0
    assert t("autoreply.off", "en") in _out(capsys)
    assert _nothing_created(env)


# --- pause and resume ---


def test_pause_creates_the_flag_and_says_so_in_one_sentence(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _enable(monkeypatch, env)
    capsys.readouterr()
    _, go = run(monkeypatch, env, "pause")
    assert go() == 0
    assert paused_flag_path(state_dir()).exists()
    lines = [line for line in _out(capsys).splitlines() if line.strip()]
    assert lines == [t("autoreply.cli.paused", "en")]
    _, go = run(monkeypatch, env, "status")
    go()
    assert t("autoreply.cli.status.paused", "en") in _out(capsys)


def test_pause_when_off_creates_nothing(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _, go = run(monkeypatch, env, "pause")
    assert go() == 0
    assert t("autoreply.off", "en") in _out(capsys)
    assert _nothing_created(env)


def test_resume_asks_once_then_resumes(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _enable(monkeypatch, env)
    _, go = run(monkeypatch, env, "pause")
    go()
    capsys.readouterr()
    terminal, go = run(monkeypatch, env, "resume", answers=["yes"])
    assert go() == 0
    assert terminal.asked == 1
    assert not paused_flag_path(state_dir()).exists()
    assert t("autoreply.cli.resumed", "en") in _out(capsys)


def test_resume_declined_keeps_it_paused(monkeypatch: pytest.MonkeyPatch, env: CliEnv) -> None:
    _enable(monkeypatch, env)
    _, go = run(monkeypatch, env, "pause")
    go()
    _, go = run(monkeypatch, env, "resume", answers=["no"])
    assert go() == 1
    assert paused_flag_path(state_dir()).exists()


def test_resume_without_a_terminal_refuses(monkeypatch: pytest.MonkeyPatch, env: CliEnv) -> None:
    _enable(monkeypatch, env)
    _, go = run(monkeypatch, env, "pause")
    go()
    _, go = run(monkeypatch, env, "resume", tty=False)
    assert go() == 1
    assert paused_flag_path(state_dir()).exists()


def test_resume_refuses_while_the_runner_is_halted_and_points_at_runner_resume(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _enable(monkeypatch, env)
    _, go = run(monkeypatch, env, "pause")
    go()
    sched = ScheduleStore(open_db(state_dir() / SAFETY_DB_NAME), SystemWallClock())
    sched.runner_set(RunnerKey.HALTED_REASON, "locked")
    capsys.readouterr()
    _, go = run(monkeypatch, env, "resume", answers=["yes"])
    assert go() == 1
    assert paused_flag_path(state_dir()).exists()
    text = _out(capsys)
    assert t("autoreply.cli.resume_refused_halted", "en") in text
    assert "runner resume" in text


# --- rules ---


def test_rules_validates_a_good_file(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    env.rules.parent.mkdir(parents=True, exist_ok=True)
    env.rules.write_text(RULES_TEMPLATE_EN, encoding="utf-8")
    _, go = run(monkeypatch, env, "rules")
    assert go() == 0
    assert t("autoreply.cli.rules_ok", "en", rules=1) in _out(capsys)


def test_rules_reports_problems_by_rule_id_and_never_prints_rule_text(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    env.rules.parent.mkdir(parents=True, exist_ok=True)
    env.rules.write_text(
        'version = 1\n[[rule]]\nid = "r1"\nany = ["hello"]\n'
        f'replies = ["see https://example.test/{HOSTILE} now"]\n',
        encoding="utf-8",
    )
    _, go = run(monkeypatch, env, "rules")
    assert go() == 1
    text = _out(capsys)
    assert t("autoreply.rule.link_in_template", "en", rule_id="r1") in text
    assert HOSTILE not in text and "example.test" not in text


def test_rules_with_no_file_says_so_and_creates_nothing(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _, go = run(monkeypatch, env, "rules")
    assert go() == 1
    assert t("autoreply.cli.rules_missing", "en") in _out(capsys)
    assert not env.rules.exists()


def test_rules_init_writes_the_template_once_and_never_overwrites(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _, go = run(monkeypatch, env, "rules", "--init")
    assert go() == 0
    assert env.rules.read_text(encoding="utf-8") == RULES_TEMPLATE_EN
    assert t("autoreply.cli.rules_template_written", "en") in _out(capsys)
    env.rules.write_text(RULES_TEMPLATE_EN + "# mine\n", encoding="utf-8")
    capsys.readouterr()
    _, go = run(monkeypatch, env, "rules", "--init")
    assert go() == 0
    assert env.rules.read_text(encoding="utf-8").endswith("# mine\n")
    assert t("autoreply.cli.rules_template_exists", "en") in _out(capsys)
    assert not autoreply_dir(state_dir()).exists()  # validating rules never turns the feature on


# --- both languages, no raw keys ---


@pytest.mark.parametrize("lang", ["en", "pt-BR"])
def test_every_command_speaks_the_language_and_never_prints_a_raw_key(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str], lang: str
) -> None:
    lines: list[str] = []
    for argv, answers in (
        (("status",), ()),
        (("enable",), ("yes",)),
        (("status",), ()),
        (("pause",), ()),
        (("status",), ()),
        (("resume",), ("yes",)),
        (("rules",), ()),
        (("disable",), ()),
    ):
        _, go = run(monkeypatch, env, *argv, answers=answers, lang=lang)
        go()
        lines += _out(capsys).splitlines()
    assert lines
    assert not [line for line in lines if KEY_PATTERN.match(line.strip())]
    if lang == "pt-BR":
        assert t("autoreply.off", "pt-BR") in lines
        assert t("autoreply.cli.paused", "pt-BR") in lines
