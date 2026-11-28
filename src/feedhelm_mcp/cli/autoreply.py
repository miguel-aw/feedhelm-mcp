"""`feedhelm autoreply status | enable | disable | pause | resume | rules | remove`.

Person-run, synchronous and tty-aware. Everything here speaks plain words (message keys through
the catalog, English and Portuguese) and never prints a comment, a username, a rule text or a
secret: problems are named by rule id and code only. Turning the autopilot on takes one explicit
yes; nothing happens by default and asking without a terminal refuses.
"""

import argparse
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final, Literal

from feedhelm_mcp.autoreply import lifecycle
from feedhelm_mcp.autoreply.ai.command import command_problem
from feedhelm_mcp.autoreply.digest import build as build_digest
from feedhelm_mcp.autoreply.killswitch import ResumeOutcome, resume
from feedhelm_mcp.autoreply.lifecycle import Preconditions, RemoveOutcome, RulesStatus
from feedhelm_mcp.autoreply.limits import effective_policy
from feedhelm_mcp.autoreply.model import AutoreplyPolicy, RuleProblem
from feedhelm_mcp.autoreply.paths import rules_path
from feedhelm_mcp.autoreply.rules_file import RULES_TEMPLATE_EN, RULES_TEMPLATE_PT, RulesFileReader
from feedhelm_mcp.autoreply.store import AutoreplyStore, StoreLimits
from feedhelm_mcp.cli import runtime
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.cli.runner import YES_WORDS, helper_installed
from feedhelm_mcp.config.paths import config_dir, state_dir
from feedhelm_mcp.config.settings import ConfigError, Settings
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.scheduling.model import RunnerKey
from feedhelm_mcp.scheduling.store import ScheduleStore
from feedhelm_mcp.setup.adapters.fs import RealFs

EXIT_ERROR: Final = 1
EXIT_CONFIG: Final = 2
SECONDS_PER_MINUTE: Final = 60
TEMPLATES: Final = {"en": RULES_TEMPLATE_EN, "pt-BR": RULES_TEMPLATE_PT}
ACTIONS: Final = {
    "status": "show whether automatic comment replies are on and how they are doing",
    "enable": "turn on automatic comment replies (asks once; nothing is on by default)",
    "disable": "turn them off and keep what was collected",
    "pause": "stop at once (the kill switch); nothing is deleted",
    "resume": "start again after a pause",
    "rules": "check your rules file (--init writes a starting one)",
    "remove": "delete everything the automatic replies saved, including the rules file",
    "enable-ai": "turn on AI-drafted replies (experimental; two typed phrases, never --yes)",
    "disable-ai": "turn off AI-drafted replies",
}
STATE_KEYS: Final = {
    "on": "autoreply.cli.status.on",
    "paused": "autoreply.cli.status.paused",
    "halted": "autoreply.cli.status.halted",
}
RULES_STATUS_KEYS: Final = {
    "ok": "autoreply.cli.status.rules_ok",
    "missing": "autoreply.cli.status.rules_missing",
    "invalid": "autoreply.cli.status.rules_invalid",
}
AI_STATUS_KEYS: Final = {
    "draft": "autoreply.cli.status.ai_draft",
    "send": "autoreply.cli.status.ai_send",
}
PROBLEM_KEYS: Final = {
    RuleProblem.BAD_VERSION: "autoreply.rule.bad_version",
    RuleProblem.TOO_MANY_RULES: "autoreply.rule.too_many_rules",
    RuleProblem.BAD_ID: "autoreply.rule.bad_id",
    RuleProblem.DUPLICATE_ID: "autoreply.rule.duplicate_id",
    RuleProblem.BAD_MATCHER: "autoreply.rule.bad_matcher",
    RuleProblem.BAD_ANY: "autoreply.rule.bad_any",
    RuleProblem.BAD_REGEX: "autoreply.rule.bad_regex",
    RuleProblem.BAD_REPLY: "autoreply.rule.bad_reply",
    RuleProblem.BAD_PLACEHOLDER: "autoreply.rule.bad_placeholder",
    RuleProblem.LINK_IN_TEMPLATE: "autoreply.rule.link_in_template",
    RuleProblem.MENTION_IN_TEMPLATE: "autoreply.rule.mention_in_template",
    RuleProblem.BAD_FILE: "autoreply.rule.bad_file",
    RuleProblem.BAD_LIMIT: "autoreply.rule.bad_limit",
    RuleProblem.BAD_PEOPLE: "autoreply.rule.bad_people",
    RuleProblem.BAD_NEVER: "autoreply.rule.bad_never",
    RuleProblem.BAD_ONLY: "autoreply.rule.bad_only",
}
_NEEDS_YES: Final = ("enable", "resume", "remove", "enable-ai")


def _stdin_isatty() -> bool:
    return sys.stdin.isatty()


def add_autoreply_parser(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    group = sub.add_parser("autoreply", help="automatic replies to comments (experimental)")
    actions = group.add_subparsers(dest="autoreply_action", required=True)
    for name, text in ACTIONS.items():
        action = actions.add_parser(name, help=text)
        action.add_argument("--config", type=Path, default=None, help="path to config.toml")
        action.add_argument("--env-file", type=Path, default=None, help="path to a .env file")
        action.add_argument("--lang", choices=["en", "pt-BR"], default=None, help="output language")
        if name in _NEEDS_YES:
            action.add_argument("--yes", action="store_true", help="do not ask; use only when you are sure")
        if name == "rules":
            action.add_argument("--init", action="store_true", help="write a starting rules file if absent")


class _Ctx:
    """Settings, language and the folders one command works with."""

    def __init__(self, ctx: runtime.CliContext) -> None:
        self.ctx = ctx
        self.settings: Settings = ctx.loaded.settings
        self.lang: Lang = ctx.lang
        self.state = state_dir()
        file = ctx.loaded.config_file
        self.config = file.parent if file is not None else config_dir()
        self.rules = rules_path(self.config)
        self.limits = StoreLimits.from_settings(self.settings)
        self.clock = SystemWallClock()

    def now(self) -> float:
        return self.clock.now().timestamp()


def _context(args: argparse.Namespace, redactor: Redactor) -> _Ctx | None:
    try:
        return _Ctx(runtime.load_cli_context(args, redactor))
    except ConfigError as exc:
        lang = resolve_language(getattr(args, "lang", None) or "auto")
        emit(t("common.config_error", lang, detail=safe_message(exc, redactor)), redactor, err=True)
        return None


def _runner_halted() -> bool:
    path = state_dir() / SAFETY_DB_NAME
    if not path.exists():
        return False
    store = ScheduleStore(open_db(path), SystemWallClock())
    return store.runner_get(RunnerKey.HALTED_REASON) is not None


def _rules_status(c: _Ctx) -> tuple[RulesStatus, int, list[str]]:
    """Status, the number of rules and one plain line per problem (rule ids and codes only)."""
    result = RulesFileReader(time.perf_counter).read(c.rules)
    lines = [t(PROBLEM_KEYS[p.code], c.lang, rule_id=p.rule_id or "") for p in result.problems]
    count = len(result.rules.rules) if result.rules is not None else 0
    return result.status, count, lines


def _ask_yes(
    question: str,
    args: argparse.Namespace,
    redactor: Redactor,
    c: _Ctx,
    is_tty: Callable[[], bool] | None,
    ask: Callable[[str], str] | None,
    *,
    preamble: str | None = None,
) -> bool | None:
    """True on a yes, False on anything else, None when there is nobody to ask (message shown)."""
    if getattr(args, "yes", False):
        return True
    if not (is_tty or _stdin_isatty)():
        emit(t("autoreply.cli.needs_terminal", c.lang), redactor, err=True)
        return None
    if preamble:
        emit(preamble, redactor)
    reader = ask if ask is not None else input
    try:
        answer = reader(question)
    except (EOFError, KeyboardInterrupt):
        answer = ""
    return answer.strip().lower() in YES_WORDS


def _preconditions(c: _Ctx) -> Preconditions:
    token = c.ctx.provider.get_secret("access_token")
    status, _, _ = _rules_status(c)
    return Preconditions(
        comments_capability="comments" in c.settings.write_capabilities,
        token_saved=token is not None,
        helper_installed=helper_installed(),
        rules=status,
    )


def cmd_autoreply_enable(
    args: argparse.Namespace,
    redactor: Redactor,
    *,
    is_tty: Callable[[], bool] | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    c = _context(args, redactor)
    if c is None:
        return EXIT_CONFIG
    if lifecycle.is_enabled(c.state, c.now, c.limits):
        emit(t("autoreply.cli.enable.already_on", c.lang), redactor)
        return 0
    if missing := lifecycle.blockers(_preconditions(c)):
        for key in missing:
            emit(t(key, c.lang), redactor, err=True)
        return EXIT_ERROR
    s = c.settings
    consent = t(
        "autoreply.cli.enable.consent",
        c.lang,
        per_hour=s.autoreply_cap_per_hour,
        per_day=s.autoreply_cap_per_day,
        minutes=s.autoreply_min_interval_minutes,
        max_age_hours=s.autoreply_max_age_hours,
        poll_minutes=s.autoreply_poll_minutes,
    )
    answer = _ask_yes(
        t("autoreply.cli.enable.question", c.lang), args, redactor, c, is_tty, ask, preamble=consent
    )
    if answer is None:
        return EXIT_ERROR
    if not answer:
        emit(t("autoreply.cli.enable.declined", c.lang), redactor)
        return 0
    report = lifecycle.enable(c.state, c.config, c.now, c.limits, TEMPLATES[c.lang])
    emit(t("autoreply.cli.enable.done", c.lang), redactor)
    if report.template_written:
        emit(t("autoreply.cli.rules_template_written", c.lang), redactor)
    return 0


def cmd_autoreply_disable(args: argparse.Namespace, redactor: Redactor) -> int:
    c = _context(args, redactor)
    if c is None:
        return EXIT_CONFIG
    if lifecycle.disable(c.state, c.now, c.limits):
        emit(t("autoreply.cli.disable.done", c.lang), redactor)
    else:
        emit(t("autoreply.off", c.lang), redactor)
    return 0


def cmd_autoreply_pause(args: argparse.Namespace, redactor: Redactor) -> int:
    c = _context(args, redactor)
    if c is None:
        return EXIT_CONFIG
    if lifecycle.pause_now(c.state, c.now, c.limits):
        emit(t("autoreply.cli.paused", c.lang), redactor)
    else:
        emit(t("autoreply.off", c.lang), redactor)
    return 0


def cmd_autoreply_resume(
    args: argparse.Namespace,
    redactor: Redactor,
    *,
    is_tty: Callable[[], bool] | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    c = _context(args, redactor)
    if c is None:
        return EXIT_CONFIG
    if not lifecycle.is_enabled(c.state, c.now, c.limits):
        emit(t("autoreply.off", c.lang), redactor)
        return 0
    halted = _runner_halted()
    if halted:
        emit(t("autoreply.cli.resume_refused_halted", c.lang), redactor, err=True)
        return EXIT_ERROR
    answer = _ask_yes(t("autoreply.cli.resume_question", c.lang), args, redactor, c, is_tty, ask)
    if answer is None:
        return EXIT_ERROR
    if not answer:
        emit(t("autoreply.cli.resume_declined", c.lang), redactor, err=True)
        return EXIT_ERROR
    store = AutoreplyStore.open(c.state, c.now, c.limits)
    try:
        outcome = resume(c.state, store, runner_halted=_runner_halted())
    finally:
        store.close()
    if outcome is ResumeOutcome.STILL_HALTED:
        emit(t("autoreply.cli.resume_refused_halted", c.lang), redactor, err=True)
        return EXIT_ERROR
    emit(t("autoreply.cli.resumed", c.lang), redactor)
    return 0


def _emit_limits(c: _Ctx, redactor: Redactor) -> None:
    """The limits in force: settings (cut to the ceilings) plus the rules file overrides, when it is ok."""
    result = RulesFileReader(time.perf_counter).read(c.rules)
    rules = result.rules
    policy = effective_policy(
        AutoreplyPolicy.from_settings(c.settings), None if rules is None else rules.limits
    )
    emit(
        t(
            "autoreply.cli.status.limits",
            c.lang,
            post=policy.per_user_per_post,
            day=policy.per_user_per_day,
            week=policy.per_user_per_week,
            total=policy.max_per_post,
            cooldown=policy.thread_cooldown_seconds // 3600,
        ),
        redactor,
    )
    if rules is not None and rules.only_reply_when:
        emit(t("autoreply.cli.status.only_rules", c.lang), redactor)


def cmd_autoreply_status(args: argparse.Namespace, redactor: Redactor) -> int:
    c = _context(args, redactor)
    if c is None:
        return EXIT_CONFIG
    status, _, _ = _rules_status(c)
    snap = lifecycle.snapshot(
        c.state,
        c.now,
        c.limits,
        runner_halted=_runner_halted(),
        rules=status,
        ai_capability="auto_reply_ai" in c.settings.autoreply_capabilities,
    )
    if snap.state == "off":
        emit(t("autoreply.off", c.lang), redactor)
        return 0
    emit(t(STATE_KEYS[snap.state], c.lang), redactor)
    if snap.last_poll_at is None:
        emit(t("autoreply.cli.status.never_checked", c.lang), redactor)
    else:
        minutes = max(0, int((c.now() - snap.last_poll_at) // SECONDS_PER_MINUTE))
        emit(t("autoreply.cli.status.last_check", c.lang, minutes=minutes), redactor)
    key, fields = build_digest(snap.counts)
    emit(t(key, c.lang, **fields), redactor)
    emit(t(RULES_STATUS_KEYS[snap.rules], c.lang), redactor)
    _emit_limits(c, redactor)
    if snap.ai != "off":
        emit(t(AI_STATUS_KEYS[snap.ai], c.lang), redactor)
    return 0


def cmd_autoreply_rules(args: argparse.Namespace, redactor: Redactor) -> int:
    c = _context(args, redactor)
    if c is None:
        return EXIT_CONFIG
    if args.init:
        written = lifecycle.write_template_if_absent(c.rules, TEMPLATES[c.lang])
        emit(
            t(
                "autoreply.cli.rules_template_written" if written else "autoreply.cli.rules_template_exists",
                c.lang,
            ),
            redactor,
        )
        return 0
    status, count, problems = _rules_status(c)
    if status == "missing":
        emit(t("autoreply.cli.rules_missing", c.lang), redactor, err=True)
        return EXIT_ERROR
    if status == "ok":
        emit(t("autoreply.cli.rules_ok", c.lang, rules=count), redactor)
        return 0
    for line in problems:
        emit(line, redactor, err=True)
    return EXIT_ERROR


def cmd_autoreply_remove(
    args: argparse.Namespace,
    redactor: Redactor,
    *,
    is_tty: Callable[[], bool] | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    c = _context(args, redactor)
    if c is None:
        return EXIT_CONFIG
    preview = lifecycle.preview_removal(c.state, c.config, c.now, c.limits)
    if not preview.anything:
        emit(t("autoreply.cli.nothing_to_remove", c.lang), redactor)
        return 0
    word = t("autoreply.cli.word_yes" if preview.rules_file else "autoreply.cli.word_no", c.lang)
    emit(t("autoreply.cli.remove_preview", c.lang, rows=preview.rows, rules=word), redactor)
    answer = _ask_yes(t("autoreply.cli.remove_question", c.lang), args, redactor, c, is_tty, ask)
    if answer is None:
        return EXIT_ERROR
    if not answer:
        emit(t("autoreply.cli.remove_declined", c.lang), redactor)
        return 0
    outcome = lifecycle.remove_everything(RealFs(c.clock), c.state, c.config)
    if outcome is RemoveOutcome.REFUSED:
        emit(t("autoreply.cli.remove_refused", c.lang), redactor, err=True)
        return EXIT_ERROR
    emit(t("autoreply.cli.remove_done", c.lang), redactor)
    return 0


def _ai_blocker(c: _Ctx) -> str | None:
    """The catalog key naming what is missing before AI drafts may be consented to, or None."""
    settings = c.settings
    if "auto_reply_ai" not in settings.autoreply_capabilities:
        return "autoreply.ai.needs_capability"
    command = settings.autoreply_ai_command
    if command is None or command_problem(command) is not None:
        return "autoreply.ai.needs_command"
    if not lifecycle.is_enabled(c.state, c.now, c.limits):
        return "autoreply.ai.needs_enable"
    return None


def _typed(prompt: str, ask: Callable[[str], str] | None) -> str:
    reader = ask if ask is not None else input
    try:
        return reader(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def cmd_autoreply_enable_ai(
    args: argparse.Namespace,
    redactor: Redactor,
    *,
    is_tty: Callable[[], bool] | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    """Two typed phrases, never --yes: the first keeps drafts for review, the second allows sending."""
    c = _context(args, redactor)
    if c is None:
        return EXIT_CONFIG
    if args.yes:
        emit(t("autoreply.ai.refused_yes", c.lang), redactor, err=True)
        return EXIT_ERROR
    if not (is_tty or _stdin_isatty)():
        emit(t("autoreply.ai.refused_terminal", c.lang), redactor, err=True)
        return EXIT_ERROR
    if (blocker := _ai_blocker(c)) is not None:
        emit(t(blocker, c.lang), redactor, err=True)
        return EXIT_ERROR
    emit(t("autoreply.ai.risk", c.lang), redactor)
    draft_phrase = t("autoreply.ai.phrase_draft", c.lang)
    if _typed(t("autoreply.ai.type_phrase", c.lang, phrase=draft_phrase) + " ", ask) != draft_phrase:
        emit(t("autoreply.ai.wrong_phrase", c.lang), redactor, err=True)
        return EXIT_ERROR
    send_phrase = t("autoreply.ai.phrase_send", c.lang)
    second = _typed(t("autoreply.ai.type_phrase_send", c.lang, phrase=send_phrase) + " ", ask)
    if second not in ("", send_phrase):
        emit(t("autoreply.ai.wrong_phrase", c.lang), redactor, err=True)
        return EXIT_ERROR
    mode: Literal["draft", "send"] = "send" if second == send_phrase else "draft"
    lifecycle.enable_ai(c.state, c.now, c.limits, mode)
    emit(t("autoreply.ai.enabled_send" if mode == "send" else "autoreply.ai.enabled_draft", c.lang), redactor)
    return 0


def cmd_autoreply_disable_ai(args: argparse.Namespace, redactor: Redactor) -> int:
    c = _context(args, redactor)
    if c is None:
        return EXIT_CONFIG
    lifecycle.disable_ai(c.state, c.now, c.limits)
    emit(t("autoreply.ai.disabled", c.lang), redactor)
    return 0


def cmd_autoreply(args: argparse.Namespace, redactor: Redactor) -> int:
    action = args.autoreply_action
    handlers: dict[str, Callable[[argparse.Namespace, Redactor], int]] = {
        "status": cmd_autoreply_status,
        "enable": cmd_autoreply_enable,
        "disable": cmd_autoreply_disable,
        "pause": cmd_autoreply_pause,
        "resume": cmd_autoreply_resume,
        "rules": cmd_autoreply_rules,
        "remove": cmd_autoreply_remove,
        "enable-ai": cmd_autoreply_enable_ai,
        "disable-ai": cmd_autoreply_disable_ai,
    }
    return handlers[action](args, redactor)
