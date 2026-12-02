"""`feedhelm runner tick | status | resume | install | uninstall`: the helper's command line.

`tick` is what the operating system starts once a minute: it must be quiet (nothing on stdout; logs go
to stderr, which the OS writes to the runner log) and must exit 0 for a normal, busy or idle pass.
The other commands are person-run and speak plain words. `install` and `uninstall` add or fully
remove the helper (setup offers the same install).
"""

import argparse
import logging
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from feedhelm_mcp.autoreply.killswitch import pause as pause_autoreply
from feedhelm_mcp.autoreply.paths import consent_exists
from feedhelm_mcp.autoreply.store import AutoreplyStore, StoreLimits
from feedhelm_mcp.cli import runtime
from feedhelm_mcp.cli import setup as cli_setup
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.compose import compose_publish
from feedhelm_mcp.config.paths import config_dir, state_dir
from feedhelm_mcp.config.settings import ConfigError
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.i18n.when import format_when
from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.runner import blocks
from feedhelm_mcp.runner.autoreply_hook import run_autoreply_after_tick
from feedhelm_mcp.runner.deps import TickDeps
from feedhelm_mcp.runner.logfile import cap_log
from feedhelm_mcp.runner.replay import ReplayContext
from feedhelm_mcp.runner.tick import run_tick
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.scheduling import meta_halt
from feedhelm_mcp.scheduling.model import RUNNER_DIR, RUNNER_LOG_NAME, RunnerKey, ScheduleState
from feedhelm_mcp.scheduling.status import RunnerStatus, runner_health
from feedhelm_mcp.scheduling.store import ScheduleStore
from feedhelm_mcp.setup.core.model import Outcome
from feedhelm_mcp.setup.core.plan import make_runner_plan
from feedhelm_mcp.setup.core.runner_hook import InstallOutcome, RunnerInstaller
from feedhelm_mcp.setup.core.server_entry import choose_executable
from feedhelm_mcp.setup.core.steps_network import runner_result

_log = logging.getLogger(__name__)

EXIT_ERROR: Final = 1
EXIT_CONFIG: Final = 2
AGENT_LABEL: Final = "local.feedhelm.runner"
YES_WORDS: Final = frozenset({"yes", "sim", "y", "s"})
PLATFORM: str = sys.platform
"""Read at call time so tests can pretend to be on another system."""


def add_runner_parser(sub: Any) -> None:
    runner = sub.add_parser("runner", help="the helper that publishes your scheduled posts")
    actions = runner.add_subparsers(dest="runner_action", required=True)
    helps = {
        "tick": "do one pass now (the system runs this every minute)",
        "status": "show how the scheduled-post helper is doing",
        "resume": "start scheduled posting again after a pause",
        "install": "turn on scheduled posts (adds the small helper to this computer)",
        "uninstall": "remove the scheduled-post helper completely",
    }
    for name, text in helps.items():
        action = actions.add_parser(name, help=text)
        action.add_argument("--config", type=Path, default=None, help="path to config.toml")
        action.add_argument("--env-file", type=Path, default=None, help="path to a .env file")
        action.add_argument("--lang", choices=["en", "pt-BR"], default=None, help="output language")
        if name in ("resume", "install", "uninstall"):
            action.add_argument("--yes", action="store_true", help="do not ask; use only when you are sure")
        if name == "resume":
            action.add_argument(
                "--early", action="store_true", help="resume before the cooling-off time ends"
            )
    resume = sub.add_parser("resume", help="start changes again after Meta signalled a restriction")
    resume.add_argument("--config", type=Path, default=None, help="path to config.toml")
    resume.add_argument("--env-file", type=Path, default=None, help="path to a .env file")
    resume.add_argument("--lang", choices=["en", "pt-BR"], default=None, help="output language")
    resume.add_argument("--yes", action="store_true", help="do not ask; use only when you are sure")
    resume.add_argument("--early", action="store_true", help="resume before the cooling-off time ends")


def _context(args: argparse.Namespace, redactor: Redactor) -> runtime.CliContext | None:
    try:
        return runtime.load_cli_context(args, redactor)
    except ConfigError as exc:
        lang = resolve_language(getattr(args, "lang", None) or "auto")
        emit(t("common.config_error", lang, detail=safe_message(exc, redactor)), redactor, err=True)
        return None


def _open_store(clock: SystemWallClock, *, create: bool) -> ScheduleStore | None:
    path = state_dir() / SAFETY_DB_NAME
    if not create and not path.exists():
        return None
    return ScheduleStore(open_db(path), clock)


async def cmd_runner_tick(args: argparse.Namespace, redactor: Redactor) -> int:
    ctx = _context(args, redactor)
    if ctx is None:
        return EXIT_CONFIG
    settings = ctx.loaded.settings
    cap_log(state_dir() / RUNNER_DIR / RUNNER_LOG_NAME, settings.runner_log_max_bytes)
    stack = compose_publish(ctx.loaded, ctx.provider, redactor, lock_wait_seconds=0.0)
    store = ScheduleStore(open_db(stack.safety.state_dir / SAFETY_DB_NAME), stack.safety.clock)
    replay = ReplayContext(
        settings=settings,
        state_dir=stack.safety.state_dir,
        resolver=stack.deps.resolver,
        file_ports=stack.file_ports,
        resumable_uploader=stack.runtime.resumable_uploader,
    )
    deps = TickDeps(settings=settings, store=store, stack=stack, replay=replay, clock=stack.safety.clock)
    async with stack.runtime.session():
        report = await run_tick(deps)
        try:  # the comment autopilot pass is additive and must never change the exit code
            base = ctx.loaded.config_file.parent if ctx.loaded.config_file else config_dir()
            await run_autoreply_after_tick(deps, base)
        except Exception:
            _log.warning("autoreply pass failed")
    _log.info("tick done: %s", report)
    return 0


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return ZoneInfo("UTC")


def _agent_installed() -> bool:
    return (Path.home() / "Library" / "LaunchAgents" / f"{AGENT_LABEL}.plist").exists()


def helper_installed() -> bool:
    """True on a Mac where the background helper is installed (the comment autopilot needs it)."""
    return PLATFORM == "darwin" and _agent_installed()


def _float(value: str | None) -> float | None:
    return None if value is None else float(value)


def cmd_runner_status(
    args: argparse.Namespace, redactor: Redactor, *, clock: SystemWallClock | None = None
) -> int:
    ctx = _context(args, redactor)
    if ctx is None:
        return EXIT_CONFIG
    lang: Lang = ctx.lang
    wall = clock or SystemWallClock()
    store = _open_store(wall, create=False)
    now = wall.now().timestamp()
    installed = _agent_installed()
    last = _float(store.runner_get(RunnerKey.LAST_TICK_AT)) if store else None
    status = RunnerStatus(
        platform_supported=PLATFORM == "darwin",
        installed=installed,
        loaded=None,
        program_exists=installed,
        last_tick_at=last,
        halted_reason=store.runner_get(RunnerKey.HALTED_REASON) if store else None,
        blocked_until=_float(store.runner_get(RunnerKey.BLOCKED_UNTIL)) if store else None,
    )
    settings = ctx.loaded.settings
    emit(t("sched.status.title", lang), redactor)
    emit(t(runner_health(status, now, settings.runner_gap_seconds), lang), redactor)
    if last is None:
        emit(t("sched.status.never_checked", lang), redactor)
    else:
        when = format_when(datetime.fromtimestamp(last, UTC), _zone(settings.timezone), lang)
        emit(t("sched.status.last_check", lang, when=when), redactor)
    items = store.list_items(include_done=True) if store else []
    count = {state: sum(1 for i in items if i.state is state) for state in ScheduleState}
    upcoming = count[ScheduleState.QUEUED] + count[ScheduleState.RUNNING]
    emit(
        t(
            "sched.status.counts",
            lang,
            upcoming=upcoming,
            missed=count[ScheduleState.MISSED],
            failed=count[ScheduleState.FAILED],
        ),
        redactor,
    )
    return 0


def _stdin_isatty() -> bool:
    return sys.stdin.isatty()


def cmd_runner_resume(
    args: argparse.Namespace,
    redactor: Redactor,
    *,
    is_tty: Callable[[], bool] | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    ctx = _context(args, redactor)
    if ctx is None:
        return EXIT_CONFIG
    lang: Lang = ctx.lang
    store = _open_store(SystemWallClock(), create=False)
    info = None if store is None else meta_halt.active(store)
    if store is None or info is None:
        emit(t("sched.runner_not_halted", lang), redactor)
        return 0
    emit(t("sched.runner_halted_note", lang), redactor)
    emit(t("halt.resume_note", lang), redactor)
    emit(t("fix.account_locked", lang), redactor)
    hours = info.hours_left(store.now())
    if hours > 0 and not getattr(args, "early", False):
        emit(t("halt.resume_cooling", lang, hours=hours), redactor, err=True)
        return EXIT_ERROR
    if not args.yes:
        if not (is_tty or _stdin_isatty)():
            emit(t("sched.resume.needs_terminal", lang), redactor, err=True)
            return EXIT_ERROR
        reader = ask if ask is not None else input
        try:
            answer = reader(t("sched.resume.question", lang))
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() not in YES_WORDS:
            emit(t("sched.resume.declined", lang), redactor, err=True)
            return EXIT_ERROR
    meta_halt.clear(store)
    blocks.clear_block(store)
    emit(t("sched.resume.done", lang), redactor)
    emit(t("halt.resume_done", lang), redactor)
    return 0


def _confirmed(
    question: str,
    args: argparse.Namespace,
    redactor: Redactor,
    lang: Lang,
    is_tty: Callable[[], bool] | None,
    ask: Callable[[str], str] | None,
) -> bool | None:
    """True on a yes, False on a no, None when there is nobody to ask (the message is already shown)."""
    if args.yes:
        return True
    if not (is_tty or _stdin_isatty)():
        emit(t("sched.install.needs_terminal", lang), redactor, err=True)
        return None
    reader = ask if ask is not None else input
    try:
        answer = reader(question)
    except (EOFError, KeyboardInterrupt):
        answer = ""
    return answer.strip().lower() in YES_WORDS


def _installer(adapters: cli_setup.Adapters) -> RunnerInstaller | None:
    """The installer for this system, or None where the helper is not available yet."""
    chosen = cli_setup.installer_selector(adapters)(adapters.env.platform)
    return chosen if chosen.platforms else None


def cmd_runner_install(
    args: argparse.Namespace,
    redactor: Redactor,
    *,
    is_tty: Callable[[], bool] | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    ctx = _context(args, redactor)
    if ctx is None:
        return EXIT_CONFIG
    lang: Lang = ctx.lang
    adapters = cli_setup.ADAPTERS()
    installer = _installer(adapters)
    if installer is None:
        emit(t("sched.runner_not_available_here", lang), redactor)
        return 0
    answer = _confirmed(t("setup.runner.question", lang), args, redactor, lang, is_tty, ask)
    if answer is None:
        return EXIT_ERROR
    if not answer:
        emit(t("setup.runner.declined", lang), redactor)
        return 0
    env = adapters.env
    choice = choose_executable(env.which, env.executable, env.platform)
    plan = make_runner_plan(choice, env.platform, ctx.loaded.config_file)
    outcome, key = runner_result(installer.install(plan, dry_run=False))
    emit(t(key, lang), redactor, err=outcome is Outcome.FAILED)
    return EXIT_ERROR if outcome is Outcome.FAILED else 0


def _pause_autoreply(settings: Any) -> None:
    """The helper is going away: pause the comment autopilot (its data and consent stay)."""
    clock = SystemWallClock()
    inbox = AutoreplyStore.open(
        state_dir(), lambda: clock.now().timestamp(), StoreLimits.from_settings(settings)
    )
    try:
        pause_autoreply(state_dir(), inbox)
    finally:
        inbox.close()


def _queued_count(store: ScheduleStore | None) -> int:
    return 0 if store is None else sum(1 for i in store.list_items() if i.state is ScheduleState.QUEUED)


def cmd_runner_uninstall(
    args: argparse.Namespace,
    redactor: Redactor,
    *,
    is_tty: Callable[[], bool] | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    ctx = _context(args, redactor)
    if ctx is None:
        return EXIT_CONFIG
    lang: Lang = ctx.lang
    adapters = cli_setup.ADAPTERS()
    installer = _installer(adapters)
    if installer is None:
        emit(t("sched.runner_not_available_here", lang), redactor)
        return 0
    store = _open_store(SystemWallClock(), create=False)
    count = _queued_count(store)
    if count > 0:
        answer = _confirmed(
            t("sched.uninstall.question", lang, count=count), args, redactor, lang, is_tty, ask
        )
        if answer is None:
            return EXIT_ERROR
        if not answer:
            emit(t("sched.uninstall.declined", lang), redactor)
            return 0
    if store is not None:
        store.cancel_all_queued("sched.cancelled_runner_removed")
        store.clear_runner_state()
    if installer.uninstall() is InstallOutcome.FAILED:
        emit(t("sched.uninstall.failed", lang), redactor, err=True)
        return EXIT_ERROR
    if consent_exists(state_dir()):
        _pause_autoreply(ctx.loaded.settings)
        emit(t("autoreply.uninstall_note", lang), redactor)
    emit(t("sched.uninstall.done", lang), redactor)
    return 0
