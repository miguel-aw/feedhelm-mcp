"""Extension point for installing the background runner (filled in by the scheduling runner).

Setup calls `select_runner_installer(platform)` and renders the outcome. The default
installer does nothing and says so honestly. The scheduling runner registers its own installer through
one import line in a registry loader; nothing OS-specific lives here (locked decision).
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from feedhelm_mcp.setup.core.ports import Environment


class InstallOutcome(StrEnum):
    INSTALLED = "installed"
    ALREADY_INSTALLED = "already_installed"
    NOT_AVAILABLE_YET = "not_available_yet"
    NEEDS_PERSON = "needs_person"
    FAILED = "failed"


@dataclass(frozen=True)
class RunnerPlan:
    """What the operating system should start every minute, and where the runner keeps its files."""

    program: tuple[str, ...]
    config_path: Path
    state_dir: Path
    log_path: Path


@dataclass(frozen=True)
class InstallProbe:
    """What the installer can see without changing anything (files and exit codes only)."""

    installed: bool
    loaded: bool | None
    program_exists: bool


class RunnerInstaller(Protocol):
    name: str
    platforms: tuple[str, ...]

    def available(self, env: Environment) -> bool: ...

    def install(self, plan: RunnerPlan, *, dry_run: bool) -> InstallOutcome: ...

    def uninstall(self) -> InstallOutcome: ...

    def status(self) -> InstallProbe: ...


class NoopRunnerInstaller:
    name = "none"
    platforms: tuple[str, ...] = ()

    def available(self, env: Environment) -> bool:
        return True

    def install(self, plan: RunnerPlan, *, dry_run: bool) -> InstallOutcome:
        return InstallOutcome.NOT_AVAILABLE_YET

    def uninstall(self) -> InstallOutcome:
        return InstallOutcome.NOT_AVAILABLE_YET

    def status(self) -> InstallProbe:
        return InstallProbe(installed=False, loaded=None, program_exists=False)


RUNNER_INSTALLERS: dict[str, RunnerInstaller] = {"none": NoopRunnerInstaller()}


def register_runner_installer(installer: RunnerInstaller) -> None:
    """Add an installer; one with the same name replaces the earlier one."""
    RUNNER_INSTALLERS[installer.name] = installer


def select_runner_installer(platform: str) -> RunnerInstaller:
    """Pure: the first registered installer listing `platform`, else the no-op default."""
    for name, installer in RUNNER_INSTALLERS.items():
        if name != "none" and platform in installer.platforms:
            return installer
    return RUNNER_INSTALLERS["none"]
