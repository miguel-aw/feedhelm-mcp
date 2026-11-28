"""The real AutoreplyEnabler: turns the comment autopilot on through the lifecycle service.

Everything it needs from the outside (is the helper installed, is a token saved, where the files
live) is handed in as plain values or callables, so tests run it over temp folders. It is only
ever called after the person said yes in the wizard (or, with yes-defaults, to refresh).
"""

import time
from collections.abc import Callable
from pathlib import Path

from feedhelm_mcp.autoreply import lifecycle
from feedhelm_mcp.autoreply.paths import rules_path
from feedhelm_mcp.autoreply.rules_file import RULES_TEMPLATE_EN, RULES_TEMPLATE_PT, RulesFileReader
from feedhelm_mcp.autoreply.store import StoreLimits
from feedhelm_mcp.setup.core.autoreply_hook import EnableOutcome


class LifecycleEnabler:
    name = "lifecycle"
    platforms: tuple[str, ...] = ("darwin",)

    def __init__(
        self,
        *,
        state_dir: Path,
        config_dir: Path,
        limits: StoreLimits,
        clock: Callable[[], float],
        language: str,
        helper_installed: Callable[[], bool],
        token_saved: Callable[[], bool],
    ) -> None:
        self._state = state_dir
        self._config = config_dir
        self._limits = limits
        self._clock = clock
        self._template = RULES_TEMPLATE_PT if language == "pt-BR" else RULES_TEMPLATE_EN
        self._helper = helper_installed
        self._token = token_saved

    def is_enabled(self) -> bool:
        return lifecycle.is_enabled(self._state, self._clock, self._limits)

    def blockers(self) -> tuple[str, ...]:
        found: list[str] = []
        if not self._token():
            found.append("setup.autoreply.needs_token")
        if not self._helper():
            found.append("setup.autoreply.needs_helper")
        if RulesFileReader(time.perf_counter).read(rules_path(self._config)).status == "invalid":
            found.append("setup.autoreply.needs_rules")
        return tuple(found)

    def enable(self, *, dry_run: bool) -> EnableOutcome:
        if dry_run:
            return EnableOutcome.ENABLED
        report = lifecycle.enable(self._state, self._config, self._clock, self._limits, self._template)
        return (
            EnableOutcome.ENABLED
            if report.result is lifecycle.EnableResult.ENABLED
            else EnableOutcome.ALREADY_ON
        )

    def refresh(self, *, dry_run: bool) -> EnableOutcome:
        """Nothing to re-create: an existing enablement is left exactly as it is."""
        return EnableOutcome.ALREADY_ON
