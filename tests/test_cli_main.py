"""CLI: version through asyncio.run, serve wiring, no token flags, redacting excepthook."""

import argparse
import asyncio
import inspect
import io
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from feedhelm_mcp import __version__
from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.redact.logging import setup_logging
from feedhelm_mcp.redact.redactor import Redactor


def test_version_output(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main.main(["version"]) == 0
    assert capsys.readouterr().out == f"feedhelm {__version__}\n"


def test_version_runs_through_asyncio_run(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    real_run = asyncio.run

    def spy(coro: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append(coro.cr_code.co_name)
        return real_run(coro, *args, **kwargs)

    monkeypatch.setattr(cli_main.asyncio, "run", spy)
    assert cli_main.main(["version"]) == 0
    assert calls == ["main_async"]


def test_handlers_are_coroutines() -> None:
    assert inspect.iscoroutinefunction(cli_main.main_async)
    assert inspect.iscoroutinefunction(cli_main.cmd_version)


def test_serve_forwards_only_set_flags(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import feedhelm_mcp.app as app

    seen: dict[str, Any] = {}

    def fake_run_serve(redactor: Redactor, **kwargs: Any) -> int:
        seen.update(kwargs)
        return 0

    runs: list[Any] = []
    monkeypatch.setattr(app, "run_serve", fake_run_serve)
    monkeypatch.setattr(cli_main.asyncio, "run", lambda *a, **k: runs.append(a))
    cfg, env = tmp_path / "c.toml", tmp_path / "e.env"
    code = cli_main.main(
        [
            "serve",
            "--graph-version",
            "v28.0",
            "--log-level",
            "DEBUG",
            "--config",
            str(cfg),
            "--env-file",
            str(env),
        ]
    )
    assert code == 0
    assert seen["overrides"] == {"graph_version": "v28.0", "log_level": "DEBUG"}
    assert seen["config_file"] == cfg
    assert seen["env_file"] == env
    assert runs == []


def test_serve_unset_flags_not_forwarded(monkeypatch: pytest.MonkeyPatch) -> None:
    import feedhelm_mcp.app as app

    seen: dict[str, Any] = {}

    def fake_run_serve(redactor: Redactor, **kwargs: Any) -> int:
        seen.update(kwargs)
        return 0

    monkeypatch.setattr(app, "run_serve", fake_run_serve)
    cli_main.main(["serve"])
    assert seen["overrides"] == {}
    assert seen["config_file"] is None
    assert seen["env_file"] is None


def _all_actions(parser: argparse.ArgumentParser) -> list[argparse.Action]:
    actions: list[argparse.Action] = []
    for action in parser._actions:
        actions.append(action)
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                actions.extend(_all_actions(sub))
    return actions


def test_no_token_or_secret_flags() -> None:
    for action in _all_actions(cli_main.build_parser()):
        assert "token" not in action.dest.lower()
        assert "secret" not in action.dest.lower()
        for flag in action.option_strings:
            assert "token" not in flag.lower()
            assert "secret" not in flag.lower()


def _spy_serve(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    import feedhelm_mcp.app as app

    calls: list[dict[str, Any]] = []

    def fake_run_serve(redactor: Redactor, **kwargs: Any) -> int:
        calls.append(kwargs)
        return 0

    monkeypatch.setattr(app, "run_serve", fake_run_serve)
    return calls


def test_no_subcommand_starts_serve(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _spy_serve(monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli_main.main([]) == 0
    assert calls == [{"config_file": None, "env_file": None, "overrides": {}}]


def test_no_subcommand_in_terminal_prints_one_bilingual_hint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = _spy_serve(monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    assert cli_main.main([]) == 0
    captured = capsys.readouterr()
    assert len(calls) == 1
    assert captured.out == ""
    lines = [line for line in captured.err.splitlines() if line]
    assert len(lines) == 1
    assert "feedhelm --help" in lines[0]
    assert "stdio" in lines[0].lower()
    assert "Ctrl" in lines[0]
    assert "Ctrl+C" in lines[0] and " / " in lines[0]  # EN and pt-BR on the same line


def test_no_subcommand_without_terminal_is_silent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _spy_serve(monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    cli_main.main([])
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_help_lists_subcommands(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main.main(["--help"]) == 0
    out = capsys.readouterr().out
    for name in ("serve", "verify", "doctor", "credentials", "version", "audit"):
        assert name in out


def test_unknown_subcommand_returns_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main.main(["nonsense"]) == 2


def test_excepthook_scrubs_and_hides_traceback(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture, canary: str
) -> None:
    redactor = Redactor()
    redactor.register(canary)
    setup_logging(redactor, stream=io.StringIO())
    hook = cli_main.make_excepthook(redactor)
    try:
        raise ValueError(f"boom {canary}")
    except ValueError as exc:
        with caplog.at_level(logging.ERROR):
            hook(type(exc), exc, exc.__traceback__)
    err = capsys.readouterr().err
    assert err.startswith("error: ValueError: boom [REDACTED]")
    assert err.count("\n") == 1
    assert "Traceback" not in err
    assert canary not in err


def test_excepthook_log_output_has_no_canary(capsys: pytest.CaptureFixture[str], canary: str) -> None:
    redactor = Redactor()
    redactor.register(canary)
    stream = io.StringIO()
    handler = setup_logging(redactor, stream=stream)
    hook = cli_main.make_excepthook(redactor)
    try:
        raise ValueError(f"boom {canary}")
    except ValueError as exc:
        hook(type(exc), exc, exc.__traceback__)
    handler.flush()
    logged = stream.getvalue()
    assert "Traceback" in logged
    assert canary not in logged


def test_main_installs_excepthook(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "excepthook", sys.__excepthook__)
    cli_main.main(["version"])
    assert sys.excepthook is not sys.__excepthook__


def _clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("FEEDHELM_")}
    env["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
    return env


def test_python_dash_m_version() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "feedhelm_mcp", "version"],
        capture_output=True,
        text=True,
        env=_clean_env(),
        check=False,
    )
    assert proc.returncode == 0
    assert proc.stdout == f"feedhelm {__version__}\n"


def test_import_of_cli_does_not_load_sdk() -> None:
    code = (
        "import sys, feedhelm_mcp.cli.main; "
        "bad=[m for m in sys.modules if m=='mcp' or m.startswith('mcp.') or m=='mcp_types']; "
        "sys.exit(1 if bad else 0)"
    )
    proc = subprocess.run([sys.executable, "-c", code], env=_clean_env(), check=False, capture_output=True)
    assert proc.returncode == 0, proc.stderr


def test_help_lists_approval_commands(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main.main(["--help"]) == 0
    out = capsys.readouterr().out
    assert "approvals" in out and "approve" in out


def test_approve_has_no_token_flag_or_argument() -> None:
    args = cli_main.build_parser().parse_args(["approve", "deadbeef"])
    assert args.command == "approve" and args.pending_id == "deadbeef"
