"""feedhelm setup: the thin shell. Temp homes and fakes only; never the real machine or Meta."""

import argparse
import os
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
import respx

from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.cli import setup as cli_setup
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.setup.adapters.fs import RealFs
from feedhelm_mcp.setup.core.model import Outcome, StepId, StepResult
from feedhelm_mcp.setup.core.ports import CommandResult
from feedhelm_mcp.setup.render import render_results
from tests.fakes.clock import FakeClock
from tests.fakes.graph_fixtures import (
    debug_token_payload,
    error_body,
    ig_account_payload,
    publishing_limit_payload,
)
from tests.fakes.setup_fakes import FakeEnvironment, FixedClock

APP_ID = "1234567890"
IG_ID = "1784000000"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "docs" / "bundle" / "feedhelm-connect-bundle.md"
ALL_SCOPES = (
    "instagram_basic",
    "pages_read_engagement",
    "pages_show_list",
    "instagram_content_publish",
    "instagram_manage_comments",
    "instagram_manage_insights",
)


class ScriptedRunner:
    """claude mcp get/add-json/remove by sub-command; counts mutations."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, argv: Sequence[str]) -> CommandResult:
        self.calls.append(list(argv))
        if argv[2] == "get":
            return CommandResult(1, "", "not found")
        return CommandResult(0, "", "")

    @property
    def mutations(self) -> list[list[str]]:
        return [c for c in self.calls if c[2] != "get"]


class Keys:
    """Scripted terminal input; fails loudly if the shell asks for more than expected."""

    def __init__(self, answers: Sequence[str] = ()) -> None:
        self._answers = list(answers)
        self.used = 0

    def __call__(self, prompt: str = "") -> str:
        self.used += 1
        if not self._answers:
            raise AssertionError("the shell asked for input that was not scripted")
        return self._answers.pop(0)


@pytest.fixture(autouse=True)
def _frozen_runtime(monkeypatch: pytest.MonkeyPatch, fake_clock: FakeClock) -> None:
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.CLOCK", fake_clock.now)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.SLEEP", fake_clock.sleep)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.NOW", lambda: NOW)


@pytest.fixture
def home() -> Path:
    return Path(os.environ["HOME"])


@pytest.fixture
def runner() -> ScriptedRunner:
    return ScriptedRunner()


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch, home: Path, runner: ScriptedRunner) -> Callable[..., Keys]:
    def _install(*, tty: bool = True, answers: Sequence[str] = (), desktop: bool = False) -> Keys:
        keys = Keys(answers)
        if desktop:
            (home / "Library" / "Application Support" / "Claude").mkdir(parents=True)
        env = FakeEnvironment(home=home, which_table={"claude": "/usr/bin/claude"}, is_tty=tty)
        adapters = cli_setup.Adapters(
            fs=RealFs(FixedClock()), runner=runner, env=env, clock=FixedClock(), input_fn=keys
        )
        monkeypatch.setattr(cli_setup, "ADAPTERS", lambda: adapters)
        return keys

    return _install


@pytest.fixture
def env_file(tmp_path: Path) -> Path:
    path = tmp_path / "setup.env"
    path.write_text(f"FEEDHELM_APP_ID={APP_ID}\nFEEDHELM_IG_USER_ID={IG_ID}\n", encoding="utf-8")
    return path


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def graph_ok(fake_graph: respx.MockRouter) -> list[respx.Route]:
    return [
        fake_graph.get("/v27.0/debug_token").respond(200, json=debug_token_payload(scopes=ALL_SCOPES)),
        fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload()),
        fake_graph.get(f"/v27.0/{IG_ID}/content_publishing_limit").respond(
            200, json=publishing_limit_payload(1)
        ),
    ]


def keys_in_env(monkeypatch: pytest.MonkeyPatch, token: str, secret: str) -> None:
    monkeypatch.setenv("FEEDHELM_ACCESS_TOKEN", token)
    monkeypatch.setenv("FEEDHELM_APP_SECRET", secret)


# --- parser ---


def _options(parser: argparse.ArgumentParser) -> list[str]:
    found: list[str] = []
    for action in parser._actions:
        found += action.option_strings
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                found += _options(sub)
    return found


def test_setup_has_the_documented_flags_and_none_that_takes_a_secret() -> None:
    parser = cli_main.build_parser()
    args = parser.parse_args(
        [
            *("setup", "--lang", "pt-BR", "--dry-run", "--yes-defaults", "--print-bundle"),
            *("--output", "x.md", "--config", "c.toml", "--env-file", "e.env"),
        ]
    )
    assert args.command == "setup" and args.lang == "pt-BR" and args.dry_run and args.yes_defaults
    setup_parser = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices[
        "setup"
    ]
    for flag in _options(setup_parser):
        assert not any(word in flag.lower() for word in ("token", "secret", "key", "password"))


def test_setup_help_exits_zero_and_mentions_setup(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main.main(["setup", "--help"]) == 0
    assert "setup" in capsys.readouterr().out


def test_main_async_routes_setup_and_unknown_commands_are_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    seen: list[str] = []

    async def fake(args: argparse.Namespace, redactor: object) -> int:
        seen.append(args.command)
        return 7

    monkeypatch.setattr(cli_main, "cmd_setup", fake)
    from feedhelm_mcp.redact.redactor import Redactor

    parser = cli_main.build_parser()
    assert asyncio.run(cli_main.main_async(parser.parse_args(["setup"]), Redactor())) == 7
    assert seen == ["setup"]
    assert asyncio.run(cli_main.main_async(argparse.Namespace(command="nope"), Redactor())) == 2


# --- end to end with fakes ---


def test_dry_run_in_portuguese_changes_nothing(
    install: Callable[..., Keys],
    runner: ScriptedRunner,
    home: Path,
    env_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fake_graph: respx.MockRouter,
    canary: str,
    meta_like_canary: str,
) -> None:
    keys_in_env(monkeypatch, meta_like_canary, canary)
    keys = install(tty=False, desktop=True)
    before = snapshot(home.parent)
    code = cli_main.main(
        ["setup", "--dry-run", "--yes-defaults", "--lang", "pt-BR", "--env-file", str(env_file)]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert snapshot(home.parent) == before
    assert runner.mutations == []
    assert keys.used == 0
    assert len(fake_graph.calls) == 0
    assert t("setup.prereq.ok", "pt-BR") in out
    assert t("setup.summary.section.your_choices", "pt-BR") in out
    assert "ainda não existem" not in out


def test_config_error_is_a_safe_message_with_exit_2(
    install: Callable[..., Keys], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    install()
    bad = tmp_path / "bad.toml"
    bad.write_text("this is = = not toml", encoding="utf-8")
    assert cli_main.main(["setup", "--config", str(bad), "--lang", "en"]) == 2
    prefix = t("common.config_error", "en", detail="X").split("X")[0].strip()
    assert prefix in capsys.readouterr().err


def test_lock_stops_with_exit_1_one_request_and_the_fix_once(
    install: Callable[..., Keys],
    fake_graph: respx.MockRouter,
    env_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    keys_in_env(monkeypatch, meta_like_canary, canary)
    install()
    fake_graph.get("/v27.0/debug_token").respond(400, json=error_body(200, 5258005, message="locked"))
    code = cli_main.main(["setup", "--yes-defaults", "--lang", "en", "--env-file", str(env_file)])
    out = capsys.readouterr().out
    assert code == 1
    assert len(fake_graph.calls) == 1
    assert out.count(t("fix.account_locked", "en")) == 1
    assert meta_like_canary not in out and canary not in out


def test_missing_keys_exit_3_with_commands_and_no_network(
    install: Callable[..., Keys],
    fake_graph: respx.MockRouter,
    env_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install()
    code = cli_main.main(["setup", "--yes-defaults", "--lang", "en", "--env-file", str(env_file)])
    out = capsys.readouterr().out
    assert code == 3
    assert "feedhelm credentials set token" in out
    assert "feedhelm credentials set app-secret" in out
    assert len(fake_graph.calls) == 0


def test_no_terminal_without_yes_defaults_exits_3_before_any_write(
    install: Callable[..., Keys], runner: ScriptedRunner, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    keys = install(tty=False)
    before = snapshot(home.parent)
    assert cli_main.main(["setup", "--lang", "en"]) == 3
    assert t("setup.prereq.need_terminal", "en") in capsys.readouterr().out
    assert snapshot(home.parent) == before and runner.calls == [] and keys.used == 0


def test_interactive_run_end_to_end(
    install: Callable[..., Keys],
    fake_graph: respx.MockRouter,
    env_file: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    keys_in_env(monkeypatch, meta_like_canary, canary)
    graph_ok(fake_graph)
    # language 1 (pt-BR), skill yes, four capabilities no, approval default, two ids kept, media no
    keys = install(answers=["1", "s", "n", "n", "n", "n", "", "", "", "n"])
    code = cli_main.main(["setup", "--env-file", str(env_file)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert keys.used == 10
    assert "example_account" in out
    assert (home / ".claude" / "skills" / "feedhelm-connect" / "SKILL.md").is_file()
    config = (Path(os.environ["XDG_CONFIG_HOME"]) / "feedhelm" / "config.toml").read_text()
    assert 'language = "pt-BR"' in config and 'approval_mode = "auto"' in config
    assert len(fake_graph.calls) == 5  # verify: token + account; doctor: token + account + quota
    assert meta_like_canary not in out


def test_one_yes_installs_the_runner_with_the_real_installer_over_fakes(
    install: Callable[..., Keys],
    runner: ScriptedRunner,
    fake_graph: respx.MockRouter,
    env_file: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    keys_in_env(monkeypatch, meta_like_canary, canary)
    graph_ok(fake_graph)
    # language, skill yes, publish yes + 3 no, approval, time zone, 2 ids kept, helper yes, media no
    keys = install(answers=["1", "s", "s", "n", "n", "n", "", "", "", "", "s", "n"])
    code = cli_main.main(["setup", "--env-file", str(env_file)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert keys.used == 12
    plist = home / "Library" / "LaunchAgents" / "local.feedhelm.runner.plist"
    assert plist.is_file()
    verbs = [c[1] for c in runner.calls if c[0] == "/bin/launchctl"]
    assert verbs == ["bootout", "enable", "bootstrap"]
    config = (Path(os.environ["XDG_CONFIG_HOME"]) / "feedhelm" / "config.toml").read_text()
    assert 'timezone = "Europe/Lisbon"' in config
    assert meta_like_canary not in plist.read_text() and canary not in plist.read_text()


def test_yes_defaults_does_not_install_the_runner_fresh(
    install: Callable[..., Keys],
    runner: ScriptedRunner,
    home: Path,
    env_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_dir = Path(os.environ["XDG_CONFIG_HOME"]) / "feedhelm"
    config_dir.mkdir(parents=True)
    (config_dir / "config.toml").write_text('write_capabilities = ["publish"]\n', encoding="utf-8")
    install(tty=False)
    cli_main.main(["setup", "--yes-defaults", "--lang", "en", "--env-file", str(env_file)])
    assert not (home / "Library" / "LaunchAgents").exists()
    assert not [c for c in runner.calls if c[0] == "/bin/launchctl"]


# --- bundle ---


def test_print_bundle_is_the_committed_bundle_and_touches_no_adapter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom() -> object:
        raise AssertionError("adapters must not be built for --print-bundle")

    monkeypatch.setattr(cli_setup, "ADAPTERS", boom)
    assert cli_main.main(["setup", "--print-bundle"]) == 0
    assert capsys.readouterr().out == BUNDLE.read_text(encoding="utf-8")


def test_print_bundle_output_writes_only_the_given_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "out" / "bundle.md"
    target.parent.mkdir()
    assert cli_main.main(["setup", "--print-bundle", "--output", str(target)]) == 0
    assert target.read_text(encoding="utf-8") == BUNDLE.read_text(encoding="utf-8")
    assert BUNDLE.read_text(encoding="utf-8").strip() not in capsys.readouterr().out


# --- rendering ---


def test_render_prints_each_fix_text_once() -> None:
    from feedhelm_mcp.setup.core.summary import SummaryLine

    results = [
        StepResult(
            StepId.VERIFY,
            Outcome.FAILED,
            "setup.verify.locked",
            {"minutes": 15},
            fix_key="fix.account_locked",
        )
    ]
    summary = [
        SummaryLine(
            "setup.summary.section.next_step",
            "setup.verify.locked",
            {"minutes": 15, "fix_key": "fix.account_locked"},
        )
    ]
    lines = render_results(results, summary, "en")
    assert sum(t("fix.account_locked", "en") in line for line in lines) == 1


def test_render_is_pt_br_when_asked() -> None:
    lines = render_results([StepResult(StepId.PREREQUISITES, Outcome.DONE, "setup.prereq.ok")], [], "pt-BR")
    assert t("setup.prereq.ok", "pt-BR") in " ".join(lines)
