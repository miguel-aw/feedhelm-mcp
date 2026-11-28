"""`approvals` and `approve`: the person-run side of `confirm` mode.

`approvals` lists what is waiting, with the complete stored payload. `approve <id>` is the ONLY
way to obtain a confirm token: it needs a real terminal and a typed yes/sim after the person has
seen the whole payload. This module is the only importer of the token issuer (AST-tested).
Everything is printed through emit(); no logging call ever sees a token.
"""

import argparse
import json
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from feedhelm_mcp.cli import runtime
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import ConfigError
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.clock import SystemWallClock, WallClock
from feedhelm_mcp.safety.pending import PendingApproval, PendingStore
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.safety.tokens_issue import PendingUnavailable, issue

EXIT_ERROR: Final = 1
EXIT_CONFIG: Final = 2
_TIME_FORMAT: Final = "%Y-%m-%d %H:%M"
YES_WORDS: Final = frozenset({"yes", "sim"})
UNAVAILABLE_KEYS: Final = {
    "unknown": "approve.unknown",
    "expired": "approve.expired",
    "issued": "approve.already",
}


def _add_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", type=Path, default=None, help="path to config.toml")
    parser.add_argument("--env-file", type=Path, default=None, help="path to a .env file")
    parser.add_argument("--lang", choices=["en", "pt-BR"], default=None, help="output language")


def add_approvals_parsers(sub: Any) -> None:
    approvals = sub.add_parser("approvals", help="list the changes waiting for your approval")
    _add_flags(approvals)
    approvals.add_argument("--json", action="store_true", help="print the list as JSON")
    approve = sub.add_parser("approve", help="approve one waiting change (run in your own terminal)")
    _add_flags(approve)
    approve.add_argument("pending_id", help="the id shown by `feedhelm approvals`")


def _context(args: argparse.Namespace, redactor: Redactor) -> runtime.CliContext | None:
    try:
        return runtime.load_cli_context(args, redactor)
    except ConfigError as exc:
        lang = resolve_language(getattr(args, "lang", None) or "auto")
        emit(t("common.config_error", lang, detail=safe_message(exc, redactor)), redactor, err=True)
        return None


def _stamp(moment: datetime) -> str:
    return moment.strftime(_TIME_FORMAT)


def _payload_lines(payload: dict[str, Any]) -> list[str]:
    """Every field, complete: strings verbatim, other values as JSON. Never shortened."""
    lines = []
    for key, value in payload.items():
        shown = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        lines.append(f"  {key}: {shown}")
    return lines


def _open_store(ctx: runtime.CliContext, redactor: Redactor, clock: WallClock) -> PendingStore | None:
    db_path = state_dir() / SAFETY_DB_NAME
    if not db_path.exists():
        return None
    return PendingStore(open_db(db_path), clock, ctx.loaded.settings.approval_ttl_seconds, redactor=redactor)


def _as_json(row: PendingApproval) -> dict[str, Any]:
    return {
        "id": row.id,
        "tool": row.tool,
        "expires_at": row.expires_at.isoformat(),
        "truncated": row.truncated,
        "payload": row.payload,
    }


def cmd_approvals(args: argparse.Namespace, redactor: Redactor, *, clock: WallClock | None = None) -> int:
    ctx = _context(args, redactor)
    if ctx is None:
        return EXIT_CONFIG
    store = _open_store(ctx, redactor, clock or SystemWallClock())
    rows = store.list_open() if store is not None else []
    if args.json:
        emit(json.dumps([_as_json(r) for r in rows], ensure_ascii=False, indent=2), redactor)
        return 0
    lang: Lang = ctx.lang
    if not rows:
        emit(t("approve.none", lang), redactor)
        return 0
    emit(t("approve.title", lang, count=len(rows)), redactor)
    for row in rows:
        emit(t("approve.row", lang, id=row.id, tool=row.tool, expires=_stamp(row.expires_at)), redactor)
        for line in _payload_lines(row.payload):
            emit(line, redactor)
    return 0


def _stdin_isatty() -> bool:
    return sys.stdin.isatty()


def cmd_approve(
    args: argparse.Namespace,
    redactor: Redactor,
    *,
    clock: WallClock | None = None,
    is_tty: Callable[[], bool] | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    ctx = _context(args, redactor)
    if ctx is None:
        return EXIT_CONFIG
    lang: Lang = ctx.lang
    if not (is_tty or _stdin_isatty)():
        emit(t("approve.needs_terminal", lang), redactor, err=True)
        return EXIT_ERROR
    wall = clock or SystemWallClock()
    store = _open_store(ctx, redactor, wall)
    row = store.get(args.pending_id) if store is not None else None
    if store is None or row is None:
        emit(t("approve.unknown", lang), redactor, err=True)
        return EXIT_ERROR
    if row.issued:
        emit(t("approve.already", lang), redactor, err=True)
        return EXIT_ERROR
    if row.expires_at <= wall.now():
        emit(t("approve.expired", lang), redactor, err=True)
        return EXIT_ERROR
    if row.truncated:
        emit(t("approve.payload_too_large", lang), redactor, err=True)
        return EXIT_ERROR
    emit(t("approve.review", lang, tool=row.tool, expires=_stamp(row.expires_at)), redactor)
    for line in _payload_lines(row.payload):
        emit(line, redactor)
    reader = ask if ask is not None else input
    try:
        answer = reader(t("approve.ask", lang))
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.strip().lower() not in YES_WORDS:
        emit(t("approve.aborted", lang), redactor, err=True)
        return EXIT_ERROR
    ttl = ctx.loaded.settings.approval_ttl_seconds
    try:
        token = issue(open_db(state_dir() / SAFETY_DB_NAME), wall, row.id, ttl)
    except PendingUnavailable as exc:
        emit(t(UNAVAILABLE_KEYS[exc.reason], lang), redactor, err=True)
        return EXIT_ERROR
    until = wall.now() + timedelta(seconds=ttl)
    emit(t("approve.issued", lang, expires=_stamp(until)), redactor)
    emit(token, redactor)  # alone on its own line, exactly once; never logged
    emit(t("approve.paste", lang), redactor)
    return 0
