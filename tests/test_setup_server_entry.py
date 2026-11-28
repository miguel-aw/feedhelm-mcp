"""Server entry for client configs: absolute path, no secrets, deterministic executable choice."""

import json
from pathlib import Path

import pytest

from feedhelm_mcp.setup.core import server_entry
from feedhelm_mcp.setup.core.model import (
    MergeOutcome,
    Outcome,
    SetupChoices,
    StepId,
    StepResult,
)
from feedhelm_mcp.setup.core.ports import CommandResult, Environment, Prompter
from feedhelm_mcp.setup.core.server_entry import (
    COMMAND,
    DISTRIBUTION,
    ExecutableChoice,
    build_python_module_entry,
    build_server_entry,
    choose_executable,
    entry_for,
    runner_program,
)
from tests.fakes.setup_fakes import FakeCommandRunner, FakeEnvironment, FakePrompter, which_from

PY = "/abs/venv/bin/python"


def test_uvx_entry() -> None:
    assert build_server_entry("/abs/path/uvx", via_uvx=True) == {
        "command": "/abs/path/uvx",
        "args": ["--with", "keyring", "--from", "feedhelm-mcp", "feedhelm", "serve"],
    }


def test_installed_entry() -> None:
    assert build_server_entry("/abs/bin/feedhelm", via_uvx=False) == {
        "command": "/abs/bin/feedhelm",
        "args": ["serve"],
    }


def test_python_module_entry() -> None:
    assert build_python_module_entry(PY) == {
        "command": PY,
        "args": ["-m", "feedhelm_mcp", "serve"],
    }


@pytest.mark.parametrize("bad", ["", "uvx", "bin/feedhelm", "./x", "~/x"])
def test_relative_or_empty_executable_rejected(bad: str) -> None:
    with pytest.raises(ValueError, match="absolute"):
        build_server_entry(bad, via_uvx=False)
    with pytest.raises(ValueError, match="absolute"):
        build_python_module_entry(bad)


def test_windows_drive_path_is_absolute_only_on_windows() -> None:
    win = "C:\\Users\\x\\feedhelm.exe"
    assert build_server_entry(win, via_uvx=False, platform="win32")["command"] == win
    with pytest.raises(ValueError):
        build_server_entry(win, via_uvx=False, platform="darwin")


def test_entries_never_carry_env_or_secret(canary: str) -> None:
    for entry in (
        build_server_entry("/a/uvx", via_uvx=True),
        build_server_entry("/a/b", via_uvx=False),
        build_python_module_entry(PY),
    ):
        assert "env" not in entry
        assert canary not in json.dumps(entry)


def test_package_is_not_published_yet() -> None:
    assert server_entry.PACKAGE_PUBLISHED is False


def test_installed_binary_wins() -> None:
    which = which_from({"feedhelm": "/abs/bin/feedhelm", "uvx": "/abs/bin/uvx"})
    choice = choose_executable(which, PY, "darwin")
    assert (choice.kind, choice.path) == ("installed", "/abs/bin/feedhelm")
    assert entry_for(choice) == {"command": "/abs/bin/feedhelm", "args": ["serve"]}


def test_uvx_present_but_unpublished_is_never_chosen() -> None:
    choice = choose_executable(which_from({"uvx": "/abs/bin/uvx"}), PY, "darwin")
    assert (choice.kind, choice.path) == ("python_module", PY)
    assert entry_for(choice) == build_python_module_entry(PY)


def test_nothing_found_falls_back_to_python_module() -> None:
    assert choose_executable(which_from({}), PY, "darwin").kind == "python_module"


def test_uvx_chosen_once_published_and_no_installed_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server_entry, "PACKAGE_PUBLISHED", True)
    choice = choose_executable(which_from({"uvx": "/abs/bin/uvx"}), PY, "darwin")
    assert (choice.kind, choice.path) == ("uvx", "/abs/bin/uvx")
    assert entry_for(choice)["args"][:4] == ["--with", "keyring", "--from", "feedhelm-mcp"]
    # published but uvx missing: still the python module
    assert choose_executable(which_from({}), PY, "darwin").kind == "python_module"
    # installed binary still beats uvx
    both = which_from({"feedhelm": "/abs/bin/feedhelm", "uvx": "/abs/bin/uvx"})
    assert choose_executable(both, PY, "darwin").kind == "installed"


def test_relative_which_result_is_ignored() -> None:
    choice = choose_executable(which_from({"feedhelm": "bin/feedhelm"}), PY, "darwin")
    assert choice.kind == "python_module"


def test_relative_python_rejected() -> None:
    with pytest.raises(ValueError, match="absolute"):
        choose_executable(which_from({}), "python3", "darwin")


# --- contracts and fakes -------------------------------------------------------------


def test_model_shapes() -> None:
    assert {s.value for s in StepId} >= {"prerequisites", "register_code", "credentials", "summary"}
    assert [o.name for o in Outcome] == ["DONE", "SKIPPED", "NEEDS_PERSON", "FAILED", "UNCHANGED"]
    assert {m.name for m in MergeOutcome} == {
        "ADDED",
        "UPDATED",
        "UNCHANGED",
        "REFUSED_BAD_SHAPE",
        "INVALID_JSON",
    }
    result = StepResult(StepId.SUMMARY, Outcome.DONE, "setup.summary.done", {}, None)
    with pytest.raises(AttributeError):
        result.outcome = Outcome.FAILED  # type: ignore[misc]
    choices = SetupChoices("en", "auto", (), None, None, False, False)
    assert choices.approval_mode == "auto"


def test_fakes_satisfy_ports(tmp_path: Path) -> None:
    prompter: Prompter = FakePrompter([True, "pt-BR", "123"])
    assert prompter.ask_yes_no("setup.q.one", True) is True
    assert prompter.ask_choice("setup.q.two", ["en", "pt-BR"], "en") == "pt-BR"
    assert prompter.ask_text("setup.q.three", r"\d+", "") == "123"
    assert isinstance(prompter, FakePrompter)
    assert prompter.asked == ["setup.q.one", "setup.q.two", "setup.q.three"]
    env: Environment = FakeEnvironment(home=tmp_path, which_table={"claude": "/abs/claude"})
    assert env.which("claude") == "/abs/claude" and env.which("nope") is None
    assert env.home == tmp_path and env.platform == "darwin"


def test_fake_runner_records_argv_and_rejects_strings() -> None:
    runner = FakeCommandRunner({"claude": CommandResult(3, "", "boom")})
    assert runner.run(["claude", "mcp", "get", "feedhelm"]).returncode == 3
    assert runner.run(["other"]).returncode == 0
    assert runner.calls == [["claude", "mcp", "get", "feedhelm"], ["other"]]
    with pytest.raises(AssertionError):
        runner.run("claude mcp list")  # type: ignore[arg-type]


# -- the program the operating system starts every minute ------------------------------------


def test_runner_program_for_an_installed_command() -> None:
    choice = ExecutableChoice("installed", "/Users/example/.local/bin/feedhelm")
    assert runner_program(choice) == ("/Users/example/.local/bin/feedhelm", "runner", "tick")


def test_runner_program_for_the_python_module() -> None:
    choice = ExecutableChoice("python_module", PY)
    assert runner_program(choice) == (PY, "-m", "feedhelm_mcp", "runner", "tick")


def test_runner_program_for_uvx() -> None:
    choice = ExecutableChoice("uvx", "/Users/example/.local/bin/uvx")
    assert runner_program(choice) == (
        "/Users/example/.local/bin/uvx",
        "--with",
        "keyring",
        "--from",
        DISTRIBUTION,
        COMMAND,
        "runner",
        "tick",
    )


@pytest.mark.parametrize("kind", ["installed", "uvx", "python_module"])
def test_runner_program_needs_an_absolute_path(kind: str) -> None:
    with pytest.raises(ValueError, match="absolute"):
        runner_program(ExecutableChoice(kind, "feedhelm"))  # type: ignore[arg-type]


def test_every_uvx_form_carries_keyring() -> None:
    for argv in (
        build_server_entry("/a/uvx", via_uvx=True)["args"],
        list(runner_program(ExecutableChoice("uvx", "/a/uvx"))[1:]),
    ):
        assert argv[:2] == ["--with", "keyring"]
