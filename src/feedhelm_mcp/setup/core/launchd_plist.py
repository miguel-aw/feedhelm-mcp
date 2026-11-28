"""The macOS LaunchAgent file for the runner, as pure data (no disk, no launchctl).

One-shot job: the OS starts `feedhelm runner tick` once a minute and at every login. A sleeping
Mac skips missed intervals, so there is no pile-up after wake, and a tick still running skips the next
firing. There is no KeepAlive (a tick that ends is not restarted in a loop). Secrets never enter the
file: the environment is an allowlist, and the runner reads its credentials itself.
"""

import plistlib
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Final

from feedhelm_mcp.setup.core.runner_hook import RunnerPlan

LABEL: Final = "local.feedhelm.runner"
"""No personal or domain-owned prefix: it only has to be unique on this machine."""
START_INTERVAL_SECONDS: Final = 60
"""One pass a minute: late posts are caught within a minute of the computer waking."""
EXIT_TIMEOUT_SECONDS: Final = 30
"""Time between the stop signal and the kill, so a publish in flight can save its row."""
FIXED_PATH: Final = "/usr/bin:/bin:/usr/sbin:/sbin"
"""A minimal search path: the runner needs no Homebrew tools, and an agent has no shell PATH anyway."""
KEPT_VARIABLES: Final = ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME")
PROTECTED_FOLDERS: Final = frozenset({"documents", "desktop", "downloads"})
"""Folders macOS guards with a privacy prompt that nobody would see in a background job."""


def plist_path(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _absolute(path: str | Path) -> bool:
    return PurePosixPath(str(path)).is_absolute()


def _check_paths(plan: RunnerPlan) -> None:
    if not plan.program or not _absolute(plan.program[0]):
        raise ValueError("the program path must be absolute")
    for path in (plan.config_path, plan.state_dir, plan.log_path):
        if not _absolute(path):
            raise ValueError("every runner path must be absolute")
        if any(part.lower() in PROTECTED_FOLDERS for part in PurePosixPath(str(path)).parts):
            raise ValueError(
                "a runner file cannot live in a privacy-protected folder (Documents, Desktop, Downloads)"
            )


def _environment(env_vars: Mapping[str, str]) -> dict[str, str]:
    kept = {"PATH": FIXED_PATH}
    for name in KEPT_VARIABLES:
        value = env_vars.get(name)
        if value and _absolute(value):
            kept[name] = value
    return kept


def build_runner_plist(plan: RunnerPlan, env_vars: Mapping[str, str]) -> dict[str, Any]:
    _check_paths(plan)
    return {
        "Label": LABEL,
        "ProgramArguments": [*plan.program, "--config", str(plan.config_path)],
        "RunAtLoad": True,
        "StartInterval": START_INTERVAL_SECONDS,
        "ExitTimeOut": EXIT_TIMEOUT_SECONDS,
        "WorkingDirectory": str(plan.state_dir),
        "StandardOutPath": str(plan.log_path),
        "StandardErrorPath": str(plan.log_path),
        "EnvironmentVariables": _environment(env_vars),
    }


def render_plist(plan: RunnerPlan, env_vars: Mapping[str, str]) -> bytes:
    return plistlib.dumps(build_runner_plist(plan, env_vars), fmt=plistlib.FMT_XML, sort_keys=True)
