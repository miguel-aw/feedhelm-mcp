"""Extension point for turning on the comment autopilot from setup.

Setup calls `select_autoreply_enabler(platform)` and renders the outcome. The default enabler does
nothing and says so honestly; the real one registers through `register_autoreply_enabler` (from
the shell, which knows the settings and the folders). Nothing OS-specific lives here, and setup
never enables the feature without one explicit yes (a yes-defaults run only refreshes).
"""

from enum import StrEnum
from typing import Protocol


class EnableOutcome(StrEnum):
    ENABLED = "enabled"
    ALREADY_ON = "already_on"
    FAILED = "failed"


class AutoreplyEnabler(Protocol):
    name: str
    platforms: tuple[str, ...]

    def is_enabled(self) -> bool: ...

    def blockers(self) -> tuple[str, ...]:
        """Catalog keys naming what is missing (empty when it can be turned on)."""
        ...

    def enable(self, *, dry_run: bool) -> EnableOutcome: ...

    def refresh(self, *, dry_run: bool) -> EnableOutcome: ...


class NoopAutoreplyEnabler:
    name = "none"
    platforms: tuple[str, ...] = ()

    def is_enabled(self) -> bool:
        return False

    def blockers(self) -> tuple[str, ...]:
        return ()

    def enable(self, *, dry_run: bool) -> EnableOutcome:
        return EnableOutcome.FAILED

    def refresh(self, *, dry_run: bool) -> EnableOutcome:
        return EnableOutcome.FAILED


AUTOREPLY_ENABLERS: dict[str, AutoreplyEnabler] = {"none": NoopAutoreplyEnabler()}


def register_autoreply_enabler(enabler: AutoreplyEnabler) -> None:
    """Add an enabler; one with the same name replaces the earlier one."""
    AUTOREPLY_ENABLERS[enabler.name] = enabler


def select_autoreply_enabler(platform: str) -> AutoreplyEnabler:
    """Pure: the first registered enabler listing `platform`, else the no-op default."""
    for name, enabler in AUTOREPLY_ENABLERS.items():
        if name != "none" and platform in enabler.platforms:
            return enabler
    return AUTOREPLY_ENABLERS["none"]
