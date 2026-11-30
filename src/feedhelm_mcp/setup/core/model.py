"""Shared setup types. Results carry message keys and fields, never prose."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from feedhelm_mcp.setup.core.ports import Clock, CommandRunner, Environment, Fs


class StepId(StrEnum):
    PREREQUISITES = "prerequisites"
    LANGUAGE = "language"
    REGISTER_CODE = "register_code"
    REGISTER_DESKTOP = "register_desktop"
    INSTALL_SKILL = "install_skill"
    CAPABILITIES = "capabilities"
    APPROVAL = "approval"
    TIMEZONE = "timezone"
    CREDENTIALS = "credentials"
    IDS = "ids"
    CONFIG = "config"
    VERIFY = "verify"
    DOCTOR = "doctor"
    RUNNER = "runner"
    AUTOREPLY = "autoreply"
    MEDIA = "media"
    SUMMARY = "summary"


class Outcome(StrEnum):
    DONE = "done"
    SKIPPED = "skipped"
    NEEDS_PERSON = "needs_person"
    FAILED = "failed"
    UNCHANGED = "unchanged"


class MergeOutcome(StrEnum):
    ADDED = "added"
    UPDATED = "updated"
    UNCHANGED = "unchanged"
    REFUSED_BAD_SHAPE = "refused_bad_shape"
    INVALID_JSON = "invalid_json"


@dataclass(frozen=True)
class StepResult:
    step: StepId
    outcome: Outcome
    message_key: str
    fields: Mapping[str, object] = field(default_factory=dict)
    fix_key: str | None = None


@dataclass(frozen=True)
class SetupChoices:
    language: Literal["auto", "en", "pt-BR"]
    approval_mode: Literal["auto", "confirm"]
    write_capabilities: tuple[str, ...]
    app_id: str | None
    ig_user_id: str | None
    assume_yes: bool
    dry_run: bool


@dataclass(frozen=True)
class RegistrationDeps:
    fs: Fs
    runner: CommandRunner
    env: Environment
    clock: Clock
    redact: Callable[[str], str]
    dry_run: bool
