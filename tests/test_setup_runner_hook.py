"""Runner installer extension point: no-op default, data-driven registry, nothing OS-specific."""

import re
from collections.abc import Iterator
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from feedhelm_mcp.setup.core import runner_hook
from feedhelm_mcp.setup.core.runner_hook import (
    InstallOutcome,
    InstallProbe,
    NoopRunnerInstaller,
    RunnerPlan,
    register_runner_installer,
    select_runner_installer,
)
from tests.fakes.setup_fakes import FakeEnvironment

PLAN = RunnerPlan(
    program=("/abs/bin/feedhelm", "runner", "tick"),
    config_path=Path("/abs/config/config.toml"),
    state_dir=Path("/abs/state/runner"),
    log_path=Path("/abs/state/runner/runner.log"),
)


class FakeInstaller:
    def __init__(self, name: str, platforms: tuple[str, ...]) -> None:
        self.name = name
        self.platforms = platforms
        self.installs: list[bool] = []

    def available(self, env: object) -> bool:
        return True

    def install(self, plan: RunnerPlan, *, dry_run: bool) -> InstallOutcome:
        self.installs.append(dry_run)
        return InstallOutcome.INSTALLED

    def uninstall(self) -> InstallOutcome:
        return InstallOutcome.INSTALLED

    def status(self) -> InstallProbe:
        return InstallProbe(installed=False, loaded=None, program_exists=False)


@pytest.fixture(autouse=True)
def _restore_registry() -> Iterator[None]:
    saved = dict(runner_hook.RUNNER_INSTALLERS)
    yield
    runner_hook.RUNNER_INSTALLERS.clear()
    runner_hook.RUNNER_INSTALLERS.update(saved)


def test_outcomes() -> None:
    assert {o.name for o in InstallOutcome} == {
        "INSTALLED",
        "ALREADY_INSTALLED",
        "NOT_AVAILABLE_YET",
        "NEEDS_PERSON",
        "FAILED",
    }


def test_plan_is_frozen_and_secret_free() -> None:
    assert set(RunnerPlan.__dataclass_fields__) == {"program", "config_path", "state_dir", "log_path"}
    with pytest.raises(FrozenInstanceError):
        PLAN.program = ("x",)  # type: ignore[misc]


def test_noop_default() -> None:
    noop = NoopRunnerInstaller()
    assert noop.name == "none"
    assert noop.available(FakeEnvironment()) is True
    assert noop.install(PLAN, dry_run=True) is InstallOutcome.NOT_AVAILABLE_YET
    assert noop.install(PLAN, dry_run=False) is InstallOutcome.NOT_AVAILABLE_YET
    assert noop.uninstall() is InstallOutcome.NOT_AVAILABLE_YET


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32", "plan9", ""])
def test_default_selection_is_noop(platform: str) -> None:
    assert isinstance(select_runner_installer(platform), NoopRunnerInstaller)


def test_registered_installer_is_selected_for_its_platform_only() -> None:
    fake = FakeInstaller("fake", ("darwin",))
    register_runner_installer(fake)
    assert select_runner_installer("darwin") is fake
    assert isinstance(select_runner_installer("linux"), NoopRunnerInstaller)
    assert select_runner_installer("darwin").install(PLAN, dry_run=True) is InstallOutcome.INSTALLED
    assert fake.installs == [True]


def test_same_name_replaces_the_first() -> None:
    first = FakeInstaller("fake", ("darwin",))
    second = FakeInstaller("fake", ("darwin",))
    register_runner_installer(first)
    register_runner_installer(second)
    assert select_runner_installer("darwin") is second


def test_registry_is_restored_between_tests() -> None:
    assert set(runner_hook.RUNNER_INSTALLERS) == {"none"}


def test_no_os_specific_strings_in_module() -> None:
    source = Path(runner_hook.__file__).read_text(encoding="utf-8")
    assert re.search(r"launchd|plist|systemd|schtasks", source, re.IGNORECASE) is None
