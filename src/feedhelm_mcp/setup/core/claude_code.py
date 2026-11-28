"""Register the server in Claude Code through the `claude` command (user scope only).

One attempt, never retried. A missing `claude` is not a failure: the person gets the exact
command to run later. The entry never carries a secret.
"""

import json
import shlex
from collections.abc import Callable, Mapping
from typing import Any, Final

from feedhelm_mcp.setup.core.model import Outcome, RegistrationDeps, StepId, StepResult

NAME: Final = "feedhelm"
DETAIL_LIMIT: Final = 300
STEP: Final = StepId.REGISTER_CODE


def _get_argv() -> list[str]:
    return ["claude", "mcp", "get", NAME]


def _add_argv(entry: Mapping[str, Any]) -> list[str]:
    return ["claude", "mcp", "add-json", NAME, json.dumps(dict(entry)), "--scope", "user"]


def _remove_argv() -> list[str]:
    return ["claude", "mcp", "remove", NAME, "--scope", "user"]


def listed_entry(stdout: str) -> tuple[str, list[str]] | None:
    """Read (command, args) from `claude mcp get` output: a JSON object or `Command:`/`Args:` lines."""
    try:
        data = json.loads(stdout)
    except ValueError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("command"), str):
        args = data.get("args", [])
        if isinstance(args, list) and all(isinstance(a, str) for a in args):
            return data["command"], list(args)
        return None
    command: str | None = None
    args_line: str | None = None
    for line in stdout.splitlines():
        key, _, value = line.strip().partition(":")
        if key == "Command" and value.strip():
            command = value.strip()
        elif key == "Args":
            args_line = value.strip()
    if command is None:
        return None
    return command, args_line.split() if args_line else []


def _same(entry: Mapping[str, Any], listed: tuple[str, list[str]] | None) -> bool:
    return listed is not None and listed == (entry["command"], list(entry.get("args", [])))


def _failed(deps: RegistrationDeps, stderr: str) -> StepResult:
    detail = deps.redact(stderr).strip()[:DETAIL_LIMIT]
    return StepResult(STEP, Outcome.FAILED, "setup.register.code.failed", {"detail": detail})


def register_claude_code(
    deps: RegistrationDeps, entry: Mapping[str, Any], ask_replace: Callable[[], bool]
) -> StepResult:
    if deps.env.which("claude") is None:
        command = shlex.join(_add_argv(entry))
        return StepResult(
            STEP, Outcome.NEEDS_PERSON, "setup.register.code.needs_person", {"command": command}
        )
    current = deps.runner.run(_get_argv())
    replacing = False
    if current.returncode == 0:
        if _same(entry, listed_entry(current.stdout)):
            return StepResult(STEP, Outcome.UNCHANGED, "setup.register.code.unchanged")
        if not deps.dry_run and not ask_replace():
            return StepResult(STEP, Outcome.SKIPPED, "setup.register.code.unchanged", {"declined": True})
        replacing = True
    if deps.dry_run:
        return StepResult(STEP, Outcome.DONE, "setup.register.code.done", {"dry_run": True})
    if replacing:
        removed = deps.runner.run(_remove_argv())
        if removed.returncode != 0:
            return _failed(deps, removed.stderr)
    added = deps.runner.run(_add_argv(entry))
    if added.returncode != 0:
        return _failed(deps, added.stderr)
    return StepResult(STEP, Outcome.DONE, "setup.register.code.done")
