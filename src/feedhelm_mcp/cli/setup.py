"""`feedhelm setup`: the thin shell around the wizard.

It builds the real adapters, hands them to the pure flow and prints what came back through
emit(), so the redactor scrubs every line last. No flag ever accepts a secret: keys are saved
by `credentials set` at a hidden prompt, and this command only checks that they are there.
"""

import argparse
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from feedhelm_mcp.autoreply.store import StoreLimits
from feedhelm_mcp.cli import runtime
from feedhelm_mcp.cli.credentials import SECRET_NAMES
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.cli.prompt import PromptUnavailable
from feedhelm_mcp.config.paths import config_dir, state_dir
from feedhelm_mcp.config.settings import ConfigError
from feedhelm_mcp.credentials.provider import SecretPresence
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.services.account import VerifyReport
from feedhelm_mcp.services.doctor import DoctorReport
from feedhelm_mcp.setup.adapters.autoreply_enabler import LifecycleEnabler
from feedhelm_mcp.setup.adapters.command_runner import SubprocessRunner
from feedhelm_mcp.setup.adapters.environment import RealEnvironment
from feedhelm_mcp.setup.adapters.fs import RealFs
from feedhelm_mcp.setup.adapters.launchd import LaunchdInstaller
from feedhelm_mcp.setup.adapters.prompter import TtyPrompter
from feedhelm_mcp.setup.core.autoreply_hook import AutoreplyEnabler, select_autoreply_enabler
from feedhelm_mcp.setup.core.bundle import INSTALL_LINES, build_bundle
from feedhelm_mcp.setup.core.model import SetupChoices, StepId
from feedhelm_mcp.setup.core.plan import Ports, RunOutcome, run_setup
from feedhelm_mcp.setup.core.ports import Clock, CommandRunner, Environment, Fs
from feedhelm_mcp.setup.core.runner_hook import RunnerInstaller, select_runner_installer
from feedhelm_mcp.setup.core.state import SetupState
from feedhelm_mcp.setup.core.steps_autoreply import SelectEnabler
from feedhelm_mcp.setup.core.steps_media import MEDIA_COMMANDS
from feedhelm_mcp.setup.core.steps_network import SelectInstaller
from feedhelm_mcp.setup.render import render_results
from feedhelm_mcp.setup.skill_files import load_skill_files

EXIT_CONFIG: Final = 2
EXIT_NEEDS_PERSON: Final = 3


class _RuntimeClock:
    def now(self) -> Any:
        return runtime.NOW()


@dataclass(frozen=True)
class Adapters:
    """Everything setup touches outside the process; tests replace ADAPTERS with fakes."""

    fs: Fs
    runner: CommandRunner
    env: Environment
    clock: Clock
    input_fn: Callable[[str], str]


def real_adapters() -> Adapters:
    clock = _RuntimeClock()
    return Adapters(RealFs(clock), SubprocessRunner(), RealEnvironment(), clock, input)


ADAPTERS: Callable[[], Adapters] = real_adapters


def add_setup_parser(sub: Any) -> None:
    setup = sub.add_parser("setup", help="guided setup: connect Claude and check your account")
    setup.add_argument("--config", type=Path, default=None, help="path to config.toml")
    setup.add_argument("--env-file", type=Path, default=None, help="path to a .env file")
    setup.add_argument("--lang", choices=["en", "pt-BR"], default=None, help="output language")
    setup.add_argument("--dry-run", action="store_true", help="show what would happen; change nothing")
    setup.add_argument(
        "--yes-defaults", action="store_true", help="do not ask; use the saved or default answers"
    )
    setup.add_argument(
        "--print-bundle", action="store_true", help="print the one-file guide to paste into Claude"
    )
    setup.add_argument("--output", type=Path, default=None, help="with --print-bundle: write to this file")


def _bundle_text() -> str:
    files = {name: data.decode("utf-8") for name, data in load_skill_files().items()}
    return build_bundle(files, INSTALL_LINES)


def _print_bundle(args: argparse.Namespace, redactor: Redactor) -> int:
    text = _bundle_text()
    if args.output is not None:
        args.output.write_text(text, encoding="utf-8")
        return 0
    emit(text, redactor, end="")
    return 0


def _present(presence: SecretPresence) -> bool:
    return presence.env or bool(presence.keyring) or presence.dotenv


def _state(ctx: runtime.CliContext) -> SetupState:
    settings = ctx.loaded.settings
    return SetupState(
        config_path=ctx.loaded.config_file,
        language=settings.language,
        approval_mode=settings.approval_mode,
        write_capabilities=tuple(settings.write_capabilities),
        app_id=settings.app_id,
        ig_user_id=settings.ig_user_id,
        timezone=settings.timezone,
    )


def _services(args: argparse.Namespace, redactor: Redactor) -> tuple[Callable[[], Any], Callable[[], Any]]:
    """verify and doctor reload the settings when called: ids typed in this run are saved by then."""

    async def verify() -> VerifyReport:
        return await runtime.verify_with(runtime.load_cli_context(args, redactor), redactor)

    async def doctor() -> DoctorReport:
        return await runtime.doctor_with(runtime.load_cli_context(args, redactor), redactor)

    return verify, doctor


def _build_ports(
    ctx: runtime.CliContext, args: argparse.Namespace, redactor: Redactor, adapters: Adapters
) -> Ports:
    provider = ctx.provider

    def presence() -> Mapping[str, bool]:
        return {
            "access_token": _present(provider.presence("access_token")),
            "app_secret": _present(provider.presence("app_secret")),
        }

    def media_presence() -> Mapping[str, bool]:
        return {name: _present(provider.presence(SECRET_NAMES[name])) for name in MEDIA_COMMANDS}

    provider.presence("access_token")  # fills in the keychain status shown by the prerequisites
    verify, doctor = _services(args, redactor)
    return Ports(
        prompter=TtyPrompter(ctx.lang, adapters.input_fn, lambda text: emit(str(text), redactor)),
        fs=adapters.fs,
        runner=adapters.runner,
        env=adapters.env,
        clock=adapters.clock,
        redact=redactor.scrub,
        skill_files=load_skill_files(),
        state=_state(ctx),
        presence=presence,
        environ=_environ(),
        detected_language=resolve_language("auto"),
        python_version=(sys.version_info.major, sys.version_info.minor),
        keyring_status=provider.keyring_status,
        verify_fn=verify,
        doctor_fn=doctor,
        select_installer=installer_selector(adapters),
        select_autoreply=autoreply_selector(ctx, adapters),
        media_presence=media_presence,
    )


def installer_selector(adapters: Adapters) -> SelectInstaller:
    """The macOS installer on a Mac; on any other system the no-op default says it comes later."""
    launchd = LaunchdInstaller(adapters.fs, adapters.runner, adapters.env, state_dir(), environ=_environ())

    def select(platform: str) -> RunnerInstaller:
        return launchd if platform in launchd.platforms else select_runner_installer(platform)

    return select


def autoreply_selector(ctx: runtime.CliContext, adapters: Adapters) -> SelectEnabler:
    """The real enabler on a Mac; elsewhere the no-op default (the helper does not exist there)."""
    file = ctx.loaded.config_file
    enabler = LifecycleEnabler(
        state_dir=state_dir(),
        config_dir=file.parent if file is not None else config_dir(),
        limits=StoreLimits.from_settings(ctx.loaded.settings),
        clock=lambda: adapters.clock.now().timestamp(),
        language=ctx.lang,
        helper_installed=lambda: installer_selector(adapters)(adapters.env.platform).status().installed,
        token_saved=lambda: ctx.provider.get_secret("access_token") is not None,
    )

    def select(platform: str) -> AutoreplyEnabler:
        return enabler if platform in enabler.platforms else select_autoreply_enabler(platform)

    return select


def _environ() -> Mapping[str, str]:
    import os

    return os.environ


def _choices(args: argparse.Namespace, state: SetupState) -> SetupChoices:
    return SetupChoices(
        language=args.lang or "auto",
        approval_mode="confirm" if state.approval_mode == "confirm" else "auto",
        write_capabilities=state.write_capabilities,
        app_id=None,
        ig_user_id=None,
        assume_yes=args.yes_defaults,
        dry_run=args.dry_run,
    )


def _language_of(outcome: RunOutcome, fallback: Lang) -> Lang:
    for result in outcome.results:
        if result.step is StepId.LANGUAGE and result.fields.get("language") == "pt-BR":
            return "pt-BR"
        if result.step is StepId.LANGUAGE and result.fields.get("language") == "en":
            return "en"
    return fallback


async def cmd_setup(args: argparse.Namespace, redactor: Redactor) -> int:
    if args.print_bundle:
        return _print_bundle(args, redactor)
    try:
        ctx = runtime.load_cli_context(args, redactor)
    except ConfigError as exc:
        lang = resolve_language(getattr(args, "lang", None) or "auto")
        emit(t("common.config_error", lang, detail=safe_message(exc, redactor)), redactor, err=True)
        return EXIT_CONFIG
    ports = _build_ports(ctx, args, redactor, ADAPTERS())
    try:
        outcome = await run_setup(ports, _choices(args, ports.state))
    except PromptUnavailable:
        emit(t("setup.prompt.unavailable", ctx.lang), redactor, err=True)
        return EXIT_NEEDS_PERSON
    for line in render_results(outcome.results, outcome.summary, _language_of(outcome, ctx.lang)):
        emit(line, redactor)
    return outcome.exit_code
