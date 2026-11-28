"""The AUTOREPLY wizard step: only with comments chosen and a healthy runner step; default no."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from feedhelm_mcp.setup.core.autoreply_hook import (
    AutoreplyEnabler,
    EnableOutcome,
    NoopAutoreplyEnabler,
    select_autoreply_enabler,
)
from feedhelm_mcp.setup.core.model import Outcome, StepId, StepResult
from feedhelm_mcp.setup.core.plan import run_setup
from tests.fakes.setup_fakes import FakeEnvironment, make_choices
from tests.test_setup_plan import by, make_ports


def _answers(*, desktop: bool = True, skill: bool = True) -> list[object]:
    head: list[object] = ["pt-BR", *([True] if desktop else []), *([True] if skill else [])]
    return [*head, True, True, False, False, "confirm", "Europe/Lisbon", "123456", "987654"]


COMMENTS_ANSWERS: list[object] = [
    "pt-BR", True, True, True, True, False, False, "confirm", "Europe/Lisbon", "123456", "987654",
]  # fmt: skip


@dataclass
class FakeEnabler:
    name: str = "fake"
    platforms: tuple[str, ...] = ("darwin",)
    enabled: bool = False
    blockers_now: tuple[str, ...] = ()
    calls: list[str] = field(default_factory=list)

    def is_enabled(self) -> bool:
        return self.enabled

    def blockers(self) -> tuple[str, ...]:
        return self.blockers_now

    def enable(self, *, dry_run: bool) -> EnableOutcome:
        self.calls.append("enable-dry" if dry_run else "enable")
        if not dry_run:
            self.enabled = True
        return EnableOutcome.ENABLED

    def refresh(self, *, dry_run: bool) -> EnableOutcome:
        self.calls.append("refresh")
        return EnableOutcome.ALREADY_ON


def _ports(enabler: AutoreplyEnabler, answers: Sequence[object], **kw: object):  # type: ignore[no-untyped-def]
    ports = make_ports(
        answers, env=FakeEnvironment(platform="darwin", which_table={"claude": "/usr/bin/claude"}), **kw
    )  # type: ignore[arg-type]
    return _with(ports, enabler)


def _with(ports, enabler):  # type: ignore[no-untyped-def]
    from dataclasses import replace

    return replace(ports, select_autoreply=lambda platform: enabler)


def _autoreply(outcome) -> StepResult | None:  # type: ignore[no-untyped-def]
    return next((r for r in outcome.results if r.step is StepId.AUTOREPLY), None)


async def test_the_step_is_not_added_when_comments_was_not_chosen() -> None:
    enabler = FakeEnabler()
    answers = [
        "pt-BR",
        True,
        True,
        False,
        False,
        False,
        False,
        "confirm",
        "Europe/Lisbon",
        "123456",
        "987654",
    ]
    outcome = await run_setup(_ports(enabler, answers), make_choices())
    assert _autoreply(outcome) is None and enabler.calls == []


async def test_it_is_asked_after_the_runner_step_and_default_is_no() -> None:
    enabler = FakeEnabler()
    ports = _ports(
        enabler, [*COMMENTS_ANSWERS, False]
    )  # the runner has no installer here, so only this question is asked
    outcome = await run_setup(ports, make_choices())
    steps = [r.step for r in outcome.results]
    assert steps[-2:] == [StepId.RUNNER, StepId.AUTOREPLY]
    assert ports.prompter.asked[-1] == "setup.autoreply.question"  # type: ignore[attr-defined]
    assert by(outcome, StepId.AUTOREPLY).outcome is Outcome.SKIPPED
    assert enabler.calls == []


async def test_one_yes_enables() -> None:
    enabler = FakeEnabler()
    outcome = await run_setup(_ports(enabler, [*COMMENTS_ANSWERS, True]), make_choices())
    result = by(outcome, StepId.AUTOREPLY)
    assert result.outcome is Outcome.DONE and result.message_key == "setup.autoreply.done"
    assert enabler.calls == ["enable"]


async def test_a_blocker_skips_without_asking() -> None:
    enabler = FakeEnabler(blockers_now=("setup.autoreply.needs_helper",))
    ports = _ports(enabler, [*COMMENTS_ANSWERS])
    outcome = await run_setup(ports, make_choices())
    result = by(outcome, StepId.AUTOREPLY)
    assert result.outcome is Outcome.SKIPPED and result.message_key == "setup.autoreply.needs_helper"
    assert "setup.autoreply.question" not in ports.prompter.asked  # type: ignore[attr-defined]
    assert enabler.calls == []


async def test_the_noop_enabler_is_used_when_nothing_is_selected() -> None:
    ports = make_ports(
        _answers(desktop=False),
        env=FakeEnvironment(platform="linux", which_table={"claude": "/usr/bin/claude"}),
    )
    outcome = await run_setup(ports, make_choices())
    result = by(outcome, StepId.AUTOREPLY)
    assert result.outcome is Outcome.SKIPPED
    assert "setup.autoreply.question" not in ports.prompter.asked  # type: ignore[attr-defined]
    assert select_autoreply_enabler("linux").platforms == ()
    assert isinstance(select_autoreply_enabler("linux"), NoopAutoreplyEnabler)


async def test_yes_defaults_never_creates_an_enablement() -> None:
    enabler = FakeEnabler(enabled=False)
    ports = _ports(
        enabler,
        [],
        state_kw={"write_capabilities": ("comments",), "language": "en", "approval_mode": "auto"},
    )
    outcome = await run_setup(ports, make_choices(assume_yes=True))
    assert enabler.calls == []
    result = _autoreply(outcome)
    assert result is not None and result.outcome is Outcome.SKIPPED
    assert result.message_key == "setup.autoreply.not_enabled_yes_defaults"


async def test_yes_defaults_only_refreshes_an_existing_enablement() -> None:
    enabler = FakeEnabler(enabled=True)
    ports = _ports(
        enabler,
        [],
        state_kw={"write_capabilities": ("comments",), "language": "en", "approval_mode": "auto"},
    )
    outcome = await run_setup(ports, make_choices(assume_yes=True))
    assert enabler.calls == ["refresh"]
    result = _autoreply(outcome)
    assert result is not None and result.outcome is not Outcome.FAILED


async def test_a_failed_runner_step_means_the_step_is_not_offered() -> None:
    class Failing:
        name = "failing"
        platforms: tuple[str, ...] = ("darwin",)

        def available(self, env: object) -> bool:
            return True

        def install(self, plan: object, *, dry_run: bool):  # type: ignore[no-untyped-def]
            from feedhelm_mcp.setup.core.runner_hook import InstallOutcome

            return InstallOutcome.FAILED

        def uninstall(self):  # type: ignore[no-untyped-def]
            from feedhelm_mcp.setup.core.runner_hook import InstallOutcome

            return InstallOutcome.FAILED

        def status(self):  # type: ignore[no-untyped-def]
            from feedhelm_mcp.setup.core.runner_hook import InstallProbe

            return InstallProbe(False, None, False)

    from dataclasses import replace

    enabler = FakeEnabler()
    ports = _ports(enabler, [*COMMENTS_ANSWERS, True])
    ports = replace(ports, select_installer=lambda platform: Failing())
    outcome = await run_setup(ports, make_choices())
    assert by(outcome, StepId.RUNNER).outcome is Outcome.FAILED
    assert "setup.autoreply.question" not in ports.prompter.asked  # type: ignore[attr-defined]
    assert enabler.calls == []


async def test_dry_run_reports_without_writing() -> None:
    enabler = FakeEnabler()
    outcome = await run_setup(
        _ports(enabler, [*_answers(desktop=False, skill=False), True]), make_choices(dry_run=True)
    )
    assert enabler.calls == ["enable-dry"]
    assert by(outcome, StepId.AUTOREPLY).fields.get("dry_run") is True


def test_the_real_enabler_is_not_the_default(tmp_path: Path) -> None:
    assert not select_autoreply_enabler("darwin").platforms
