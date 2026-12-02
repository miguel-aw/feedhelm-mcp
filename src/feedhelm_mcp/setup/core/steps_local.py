"""The local (no network) setup steps. Pure functions over ports; results carry message keys.

None of these steps ever receives or returns a secret value: the credentials gate sees only
presence flags, and the ids step rejects anything shaped like a token without echoing it.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from feedhelm_mcp.config.capabilities import ADVANCED_CAPABILITIES, SETUP_CAPABILITIES, WRITE_CAPABILITIES
from feedhelm_mcp.scheduling.timeparse import is_known_zone, zone_from_localtime_target
from feedhelm_mcp.setup.core.locations import desktop_app_dir
from feedhelm_mcp.setup.core.model import Outcome, SetupChoices, StepId, StepResult
from feedhelm_mcp.setup.core.ports import Environment, Fs, Prompter
from feedhelm_mcp.setup.core.server_entry import ExecutableChoice, choose_executable, is_absolute
from feedhelm_mcp.setup.core.skill_install import SKILL_DIR
from feedhelm_mcp.setup.core.state import SetupState

MIN_PYTHON: Final = (3, 12)
MAX_ID_ATTEMPTS: Final = 3
ID_PATTERN: Final = re.compile(r"[0-9]{1,32}")
ANY_TEXT: Final = r"[^\n]*"
TOKEN_PREFIX: Final = "EAA"  # noqa: S105 - a command line, not a secret
BUNDLE_PATH: Final = "docs/bundle/feedhelm-connect-bundle.md"
TOKEN_COMMAND: Final = "feedhelm credentials set token"  # noqa: S105 - a command line, not a secret
SECRET_COMMAND: Final = "feedhelm credentials set app-secret"  # noqa: S105 - a command line, not a secret
LANGUAGE_OPTIONS: Final = ("pt-BR", "en")
APPROVAL_OPTIONS: Final = ("auto", "confirm")

CAPABILITY_KEYS: Final[Mapping[str, str]] = {
    "publish": "setup.capabilities.option.publish",
    "comments": "setup.capabilities.option.comments",
    "messages": "setup.capabilities.option.messages",
    "delete": "setup.capabilities.option.delete",
}


@dataclass(frozen=True)
class PrereqOutcome:
    result: StepResult
    choice: ExecutableChoice | None


def _fail(key: str, fix: str | None = None) -> PrereqOutcome:
    return PrereqOutcome(StepResult(StepId.PREREQUISITES, Outcome.FAILED, key, fix_key=fix), None)


def _desktop_present(env: Environment, fs: Fs) -> bool:
    folder = desktop_app_dir(env.platform, env.home, env.home / "AppData" / "Roaming")
    return folder is not None and fs.exists(Path(folder))


def step_prerequisites(
    env: Environment,
    fs: Fs,
    choices: SetupChoices,
    *,
    python_version: tuple[int, int],
    keyring_status: str,
) -> PrereqOutcome:
    if python_version < MIN_PYTHON:
        return _fail("setup.prereq.python_old", "setup.prereq.python_old_fix")
    if not is_absolute(env.executable, env.platform):
        return _fail("setup.prereq.executable_relative")
    choice = choose_executable(env.which, env.executable, env.platform)
    if not env.is_tty and not choices.assume_yes:
        return PrereqOutcome(
            StepResult(StepId.PREREQUISITES, Outcome.NEEDS_PERSON, "setup.prereq.need_terminal"), choice
        )
    fields: dict[str, object] = {
        "python": f"{python_version[0]}.{python_version[1]}",
        "executable": choice.path,
        "executable_kind": choice.kind,
        "claude": env.which("claude") is not None,
        "desktop": _desktop_present(env, fs),
        "keyring": keyring_status,
        "tty": env.is_tty,
    }
    return PrereqOutcome(StepResult(StepId.PREREQUISITES, Outcome.DONE, "setup.prereq.ok", fields), choice)


def _outcome(changed: bool) -> Outcome:
    return Outcome.DONE if changed else Outcome.UNCHANGED


def step_language(prompter: Prompter, choices: SetupChoices, state: SetupState, detected: str) -> StepResult:
    stored = state.language if state.language != "auto" else None
    language: str
    if choices.language != "auto":
        language = choices.language
    elif choices.assume_yes:
        language = stored or detected
    else:
        language = prompter.ask_choice_bilingual(
            "setup.language.question", LANGUAGE_OPTIONS, stored or detected
        )
    prompter.set_language(language)
    return StepResult(
        StepId.LANGUAGE, _outcome(language != stored), "setup.language.chosen", {"language": language}
    )


def step_capabilities(prompter: Prompter, choices: SetupChoices, state: SetupState) -> StepResult:
    current = tuple(c for c in WRITE_CAPABILITIES if c in state.write_capabilities)
    if choices.assume_yes:
        chosen = current
    else:
        prompter.say("setup.capabilities.intro")
        asked = tuple(c for c in SETUP_CAPABILITIES if prompter.ask_yes_no(CAPABILITY_KEYS[c], c in current))
        kept = tuple(c for c in ADVANCED_CAPABILITIES if c in current)  # set by hand: setup never drops it
        chosen = (*asked, *kept)
        prompter.say("setup.capabilities.later_note")
    fields: dict[str, object] = {
        "write_capabilities": chosen,
        "none_default_key": "setup.capabilities.none_default",
        "later_note_key": "setup.capabilities.later_note",
    }
    return StepResult(StepId.CAPABILITIES, _outcome(chosen != current), "setup.capabilities.chosen", fields)


def step_approval(prompter: Prompter, choices: SetupChoices, state: SetupState) -> StepResult:
    current = state.approval_mode if state.approval_mode in APPROVAL_OPTIONS else "auto"
    if choices.assume_yes:
        mode = current
    else:
        for key in ("setup.approval.intro", "setup.approval.auto", "setup.approval.confirm"):
            prompter.say(key)
        mode = prompter.ask_choice("setup.approval.question", APPROVAL_OPTIONS, current)
    return StepResult(
        StepId.APPROVAL,
        _outcome(mode != state.approval_mode),
        "setup.approval.chosen",
        {"approval_mode": mode},
    )


def _default_zone(env: Environment, state: SetupState) -> str | None:
    if state.timezone and is_known_zone(state.timezone):
        return state.timezone
    return zone_from_localtime_target(env.localtime_target) if env.localtime_target else None


def _ask_zone(prompter: Prompter, default: str | None) -> str | None:
    for _ in range(MAX_ID_ATTEMPTS):
        answer = prompter.ask_text("setup.timezone.question", ANY_TEXT, default or "").strip()
        if is_known_zone(answer):
            return answer
        prompter.say("setup.timezone.invalid")
    return None


def step_timezone(
    prompter: Prompter,
    env: Environment,
    choices: SetupChoices,
    state: SetupState,
    capabilities: Sequence[str],
) -> StepResult | None:
    """Only when publishing is chosen: scheduled times need the person's own zone (asked once)."""
    if "publish" not in capabilities:
        return None
    default = _default_zone(env, state)
    zone = default if choices.assume_yes else _ask_zone(prompter, default)
    if zone is None:
        return StepResult(StepId.TIMEZONE, Outcome.SKIPPED, "setup.timezone.unknown")
    return StepResult(
        StepId.TIMEZONE, _outcome(zone != state.timezone), "setup.timezone.chosen", {"timezone": zone}
    )


def looks_like_token(answer: str) -> bool:
    return answer.startswith(TOKEN_PREFIX) or len(answer) > 32


def _ask_id(prompter: Prompter, question_key: str, current: str | None) -> str | None:
    """Up to MAX_ID_ATTEMPTS answers; None when none was usable. The answer is never echoed."""
    for _ in range(MAX_ID_ATTEMPTS):
        answer = prompter.ask_text(question_key, ANY_TEXT, current or "").strip()
        if not answer and current:
            return current
        if looks_like_token(answer):
            prompter.say("setup.ids.looks_like_token")
        elif ID_PATTERN.fullmatch(answer):
            return answer
        else:
            prompter.say("setup.ids.invalid")
    return None


def step_ids(prompter: Prompter, choices: SetupChoices, state: SetupState) -> StepResult:
    questions = (
        ("app_id", "setup.ids.app_id_question", choices.app_id or state.app_id),
        ("ig_user_id", "setup.ids.ig_user_id_question", choices.ig_user_id or state.ig_user_id),
    )
    values: dict[str, object] = {}
    for name, question, current in questions:
        provided = getattr(choices, name)
        if provided is not None or choices.assume_yes:
            value = provided or current
        else:
            value = _ask_id(prompter, question, current)
        if value is None:
            key = "setup.ids.missing" if choices.assume_yes else "setup.ids.gave_up"
            return StepResult(StepId.IDS, Outcome.NEEDS_PERSON, key, {"which": name})
        values[name] = value
    changed = values["app_id"] != state.app_id or values["ig_user_id"] != state.ig_user_id
    return StepResult(StepId.IDS, _outcome(changed), "setup.ids.chosen", values)


def _missing(presence: Mapping[str, bool]) -> list[str]:
    return [name for name in ("access_token", "app_secret") if not presence.get(name, False)]


def _gate_fields(missing: list[str]) -> dict[str, object]:
    return {
        "missing": ",".join(missing),
        "token_command": TOKEN_COMMAND,
        "secret_command": SECRET_COMMAND,
        "skill_name": SKILL_DIR,
        "bundle_path": BUNDLE_PATH,
    }


def step_credentials_gate(
    prompter: Prompter,
    env: Environment,
    choices: SetupChoices,
    presence: Callable[[], Mapping[str, bool]],
) -> StepResult:
    """Presence flags only. At most one wait and one re-read; the person saves secrets elsewhere."""
    missing = _missing(presence())
    if missing:
        fields = _gate_fields(missing)
        if env.is_tty and not choices.assume_yes:
            prompter.say("setup.credentials.missing", **fields)
            prompter.wait_enter("setup.credentials.press_enter")
            missing = _missing(presence())
            fields = _gate_fields(missing)
        if missing:
            return StepResult(StepId.CREDENTIALS, Outcome.NEEDS_PERSON, "setup.credentials.missing", fields)
    return StepResult(StepId.CREDENTIALS, Outcome.DONE, "setup.credentials.present")
