"""Claude Code registration step: argv lists through the runner port, consent, no retries."""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from feedhelm_mcp.setup.core.claude_code import register_claude_code
from feedhelm_mcp.setup.core.model import Outcome, RegistrationDeps, StepId
from feedhelm_mcp.setup.core.ports import CommandResult
from tests.fakes.setup_fakes import FakeEnvironment

ENTRY = {"command": "/abs/venv/bin/python", "args": ["-m", "feedhelm_mcp", "serve"]}
GET = ["claude", "mcp", "get", "feedhelm"]
ADD = ["claude", "mcp", "add-json", "feedhelm", json.dumps(ENTRY), "--scope", "user"]
REMOVE = ["claude", "mcp", "remove", "feedhelm", "--scope", "user"]
CANARY = "CANARY-SECRET-9f3a"


class ScriptedRunner:
    def __init__(self, results: dict[str, CommandResult]) -> None:
        self.calls: list[list[str]] = []
        self._results = results

    def run(self, argv: Sequence[str]) -> CommandResult:
        self.calls.append(list(argv))
        return self._results.get(argv[2], CommandResult(0, "", ""))


class Clock:
    def now(self):  # type: ignore[no-untyped-def]
        raise AssertionError("not used")


def deps(
    runner: ScriptedRunner,
    *,
    has_claude: bool = True,
    dry_run: bool = False,
    redact=lambda s: s.replace(CANARY, "***"),
) -> RegistrationDeps:
    env = FakeEnvironment(which_table={"claude": "/usr/bin/claude"} if has_claude else {})
    return RegistrationDeps(
        fs=None,  # type: ignore[arg-type]
        runner=runner,
        env=env,
        clock=Clock(),  # type: ignore[arg-type]
        redact=redact,
        dry_run=dry_run,
    )


def listing(command: str, args: list[str]) -> str:
    return (
        f"instagram:\n  Scope: User config\n  Type: stdio\n  Command: {command}\n  Args: {' '.join(args)}\n"
    )


def yes() -> bool:
    return True


def no() -> bool:
    return False


def refuse() -> bool:
    raise AssertionError("consent must not be asked")


def test_claude_absent_needs_person_with_exact_command() -> None:
    runner = ScriptedRunner({})
    result = register_claude_code(deps(runner, has_claude=False), ENTRY, refuse)
    assert runner.calls == []
    assert result.step is StepId.REGISTER_CODE
    assert result.outcome is Outcome.NEEDS_PERSON
    assert result.message_key == "setup.register.code.needs_person"
    command = str(result.fields["command"])
    assert command.startswith("claude mcp add-json feedhelm ")
    assert "--scope user" in command
    assert json.dumps(ENTRY) in command or "feedhelm_mcp" in command


def test_not_registered_adds_once_with_documented_argv() -> None:
    runner = ScriptedRunner({"get": CommandResult(1, "", "not found")})
    result = register_claude_code(deps(runner), ENTRY, refuse)
    assert runner.calls == [GET, ADD]
    assert result.outcome is Outcome.DONE
    assert result.message_key == "setup.register.code.done"


def test_identical_entry_is_unchanged() -> None:
    runner = ScriptedRunner({"get": CommandResult(0, listing(ENTRY["command"], ENTRY["args"]), "")})  # type: ignore[arg-type]
    result = register_claude_code(deps(runner), ENTRY, refuse)
    assert runner.calls == [GET]
    assert result.outcome is Outcome.UNCHANGED
    assert result.message_key == "setup.register.code.unchanged"


def test_identical_entry_as_json_is_unchanged() -> None:
    runner = ScriptedRunner({"get": CommandResult(0, json.dumps(ENTRY), "")})
    assert register_claude_code(deps(runner), ENTRY, refuse).outcome is Outcome.UNCHANGED


def test_different_entry_consent_yes_removes_then_adds() -> None:
    runner = ScriptedRunner({"get": CommandResult(0, listing("/other/python", ["serve"]), "")})
    result = register_claude_code(deps(runner), ENTRY, yes)
    assert runner.calls == [GET, REMOVE, ADD]
    assert result.outcome is Outcome.DONE


def test_different_entry_consent_no_is_skipped() -> None:
    runner = ScriptedRunner({"get": CommandResult(0, listing("/other/python", ["serve"]), "")})
    result = register_claude_code(deps(runner), ENTRY, no)
    assert runner.calls == [GET]
    assert result.outcome is Outcome.SKIPPED


def test_unparseable_existing_listing_counts_as_different() -> None:
    runner = ScriptedRunner({"get": CommandResult(0, "something unexpected", "")})
    result = register_claude_code(deps(runner), ENTRY, no)
    assert result.outcome is Outcome.SKIPPED
    assert runner.calls == [GET]


def test_add_failure_is_failed_redacted_truncated_and_not_retried() -> None:
    stderr = f"boom {CANARY} " + "x" * 1000
    runner = ScriptedRunner({"get": CommandResult(1, "", ""), "add-json": CommandResult(2, "", stderr)})
    result = register_claude_code(deps(runner), ENTRY, refuse)
    assert result.outcome is Outcome.FAILED
    assert result.message_key == "setup.register.code.failed"
    detail = str(result.fields["detail"])
    assert CANARY not in detail
    assert len(detail) <= 300
    assert [c[2] for c in runner.calls].count("add-json") == 1


def test_dry_run_makes_no_changing_call() -> None:
    runner = ScriptedRunner({"get": CommandResult(1, "", "")})
    result = register_claude_code(deps(runner, dry_run=True), ENTRY, refuse)
    assert runner.calls == [GET]
    assert result.outcome is Outcome.DONE
    assert result.fields["dry_run"] is True


def test_dry_run_with_different_entry_does_not_remove() -> None:
    runner = ScriptedRunner({"get": CommandResult(0, listing("/other", ["serve"]), "")})
    result = register_claude_code(deps(runner, dry_run=True), ENTRY, yes)
    assert all(c[2] == "get" for c in runner.calls)
    assert result.fields["dry_run"] is True


def test_user_scope_only_and_no_project_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cwd = tmp_path / "cwd"
    monkeypatch.chdir(cwd)
    runner = ScriptedRunner({"get": CommandResult(0, listing("/other", ["serve"]), "")})
    register_claude_code(deps(runner), ENTRY, yes)
    for argv in runner.calls:
        if "--scope" in argv:
            assert argv[argv.index("--scope") + 1] == "user"
    assert list(cwd.iterdir()) == []


def test_canary_never_reaches_argv_or_fields() -> None:
    runner = ScriptedRunner({"get": CommandResult(1, "", "")})
    result = register_claude_code(deps(runner), ENTRY, refuse)
    assert CANARY not in json.dumps(runner.calls) + repr(result.fields)
