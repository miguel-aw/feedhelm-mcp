"""Register the server in the Claude Desktop config: merge one entry, back up, write atomically.

The app directory must already exist (no app, nothing to do). A config that is not valid or
has the wrong shape is left byte-for-byte alone and the person is told where it is.
"""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from feedhelm_mcp.setup.core.desktop_merge import (
    merge_server_entry,
    parse_desktop_config,
    render_desktop_config,
)
from feedhelm_mcp.setup.core.locations import desktop_config_path
from feedhelm_mcp.setup.core.model import MergeOutcome, Outcome, RegistrationDeps, StepId, StepResult

NAME: Final = "feedhelm"
STEP: Final = StepId.REGISTER_DESKTOP
RESTART_HINT: Final = "setup.register.desktop.restart_hint"


def _appdata(home: Path) -> Path:
    return home / "AppData" / "Roaming"


def register_desktop(
    deps: RegistrationDeps,
    entry: Mapping[str, Any],
    ask_replace: Callable[[], bool],
    ask_proceed: Callable[[], bool],
) -> StepResult:
    env = deps.env
    located = desktop_config_path(env.platform, env.home, _appdata(env.home))
    if located is None or not deps.fs.exists(Path(located).parent):
        return StepResult(STEP, Outcome.SKIPPED, "setup.register.desktop.skipped_no_app")
    path = Path(located)
    config: dict[str, Any] = {}
    existed = deps.fs.exists(path)
    if existed:
        parsed, problem = parse_desktop_config(deps.fs.read_bytes(path))
        if parsed is None or problem is not None:
            return StepResult(
                STEP, Outcome.NEEDS_PERSON, "setup.register.desktop.invalid_file", {"path": str(path)}
            )
        config = parsed
    merged, outcome = merge_server_entry(config, NAME, entry)
    if outcome is MergeOutcome.REFUSED_BAD_SHAPE:
        return StepResult(STEP, Outcome.NEEDS_PERSON, "setup.register.desktop.bad_shape", {"path": str(path)})
    if outcome is MergeOutcome.UNCHANGED:
        return StepResult(STEP, Outcome.UNCHANGED, "setup.register.desktop.unchanged")
    if deps.dry_run:
        return StepResult(STEP, Outcome.DONE, "setup.register.desktop.done", {"dry_run": True})
    consent = ask_replace if outcome is MergeOutcome.UPDATED else ask_proceed
    if not consent():
        return StepResult(STEP, Outcome.SKIPPED, "setup.register.desktop.unchanged", {"declined": True})
    deps.fs.write_atomic(path, render_desktop_config(merged).encode("utf-8"), backup=existed)
    return StepResult(STEP, Outcome.DONE, "setup.register.desktop.done", {"hint_key": RESTART_HINT})
