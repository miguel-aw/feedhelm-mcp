"""The LaunchAgent file as pure data: one-shot every minute, absolute paths, never a secret."""

import plistlib
from pathlib import Path

import pytest

from feedhelm_mcp.setup.core.launchd_plist import (
    LABEL,
    START_INTERVAL_SECONDS,
    build_runner_plist,
    plist_path,
    render_plist,
)
from feedhelm_mcp.setup.core.runner_hook import RunnerPlan

HOME = Path("/Users/example")
PLAN = RunnerPlan(
    program=("/Users/example/.local/bin/feedhelm", "runner", "tick"),
    config_path=HOME / ".config" / "feedhelm" / "config.toml",
    state_dir=HOME / ".local" / "state" / "feedhelm" / "runner",
    log_path=HOME / ".local" / "state" / "feedhelm" / "runner" / "runner.log",
)
ENV = {
    "HOME": "/Users/example",
    "PATH": "/opt/homebrew/bin:/usr/bin",
    "XDG_CONFIG_HOME": "/Users/example/.config",
    "XDG_STATE_HOME": "/Users/example/.local/state",
}


def test_label_and_path() -> None:
    assert LABEL == "local.feedhelm.runner"
    assert plist_path(HOME) == HOME / "Library" / "LaunchAgents" / "local.feedhelm.runner.plist"


def test_the_plist_is_a_one_shot_every_minute() -> None:
    plist = build_runner_plist(PLAN, ENV)
    assert plist["Label"] == LABEL
    assert plist["ProgramArguments"] == [
        "/Users/example/.local/bin/feedhelm",
        "runner",
        "tick",
        "--config",
        "/Users/example/.config/feedhelm/config.toml",
    ]
    assert plist["RunAtLoad"] is True
    assert plist["StartInterval"] == START_INTERVAL_SECONDS == 60
    assert plist["ExitTimeOut"] == 30
    assert "KeepAlive" not in plist and "ProcessType" not in plist


def test_files_live_under_the_runner_state_folder() -> None:
    plist = build_runner_plist(PLAN, ENV)
    assert plist["WorkingDirectory"] == str(PLAN.state_dir)
    assert plist["StandardOutPath"] == plist["StandardErrorPath"] == str(PLAN.log_path)


def test_environment_is_an_allowlist_with_a_fixed_path() -> None:
    plist = build_runner_plist(PLAN, ENV)
    assert plist["EnvironmentVariables"] == {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": "/Users/example",
        "XDG_CONFIG_HOME": "/Users/example/.config",
        "XDG_STATE_HOME": "/Users/example/.local/state",
    }


def test_xdg_variables_are_left_out_when_not_set() -> None:
    plist = build_runner_plist(PLAN, {"HOME": "/Users/example"})
    assert plist["EnvironmentVariables"] == {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": "/Users/example",
    }


def test_secrets_and_other_variables_never_reach_the_file() -> None:
    canary = "CANARY-PLIST-SECRET-123"
    noisy = {
        **ENV,
        "FEEDHELM_ACCESS_TOKEN": canary,
        "MY_TOKEN": canary,
        "APP_SECRET": canary,
        "AWS_KEY": canary,
        "DB_PASSWORD": canary,
        "SOMETHING_ELSE": canary,
    }
    data = render_plist(PLAN, noisy)
    assert canary.encode() not in data
    parsed = plistlib.loads(data)
    assert set(parsed["EnvironmentVariables"]) == {"PATH", "HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"}


def test_a_relative_xdg_value_is_dropped() -> None:
    plist = build_runner_plist(PLAN, {"HOME": "/Users/example", "XDG_STATE_HOME": "relative/state"})
    assert "XDG_STATE_HOME" not in plist["EnvironmentVariables"]


def test_render_round_trips_as_xml() -> None:
    data = render_plist(PLAN, ENV)
    assert data.startswith(b"<?xml")
    assert plistlib.loads(data) == build_runner_plist(PLAN, ENV)


@pytest.mark.parametrize(
    "bad",
    [
        RunnerPlan(("feedhelm", "runner", "tick"), PLAN.config_path, PLAN.state_dir, PLAN.log_path),
        RunnerPlan(PLAN.program, Path("config.toml"), PLAN.state_dir, PLAN.log_path),
        RunnerPlan(PLAN.program, PLAN.config_path, Path("state/runner"), PLAN.log_path),
        RunnerPlan(PLAN.program, PLAN.config_path, PLAN.state_dir, Path("runner.log")),
    ],
)
def test_every_path_must_be_absolute(bad: RunnerPlan) -> None:
    with pytest.raises(ValueError, match="absolute"):
        build_runner_plist(bad, ENV)


@pytest.mark.parametrize("folder", ["Documents", "Desktop", "Downloads", "documents"])
def test_privacy_protected_folders_are_refused(folder: str) -> None:
    state = HOME / folder / "feedhelm" / "runner"
    plan = RunnerPlan(PLAN.program, PLAN.config_path, state, state / "runner.log")
    with pytest.raises(ValueError, match="protected"):
        build_runner_plist(plan, ENV)
    config = RunnerPlan(PLAN.program, HOME / folder / "config.toml", PLAN.state_dir, PLAN.log_path)
    with pytest.raises(ValueError, match="protected"):
        build_runner_plist(config, ENV)
