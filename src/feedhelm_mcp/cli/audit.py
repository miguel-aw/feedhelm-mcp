"""`feedhelm audit`: read the local record of changes made through this tool."""

import argparse
import json
from pathlib import Path
from typing import Any, Final

from feedhelm_mcp.cli import runtime
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import ConfigError
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME, AuditLog
from feedhelm_mcp.safety.clock import SystemWallClock

EXIT_CONFIG: Final = 2
DEFAULT_LIMIT: Final = 20
MAX_LIMIT: Final = 100


def add_audit_parser(sub: Any) -> None:
    audit = sub.add_parser("audit", help="show the recorded changes made through this tool")
    audit.add_argument("--config", type=Path, default=None, help="path to config.toml")
    audit.add_argument("--env-file", type=Path, default=None, help="path to a .env file")
    audit.add_argument("--lang", choices=["en", "pt-BR"], default=None, help="output language")
    audit.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="how many entries (default 20)")
    audit.add_argument("--tool", default=None, help="only entries of this tool")
    audit.add_argument("--json", action="store_true", help="print the entries as JSON")


async def cmd_audit(args: argparse.Namespace, redactor: Redactor) -> int:
    try:
        ctx = runtime.load_cli_context(args, redactor)
    except ConfigError as exc:
        lang = resolve_language(getattr(args, "lang", None) or "auto")
        emit(t("common.config_error", lang, detail=safe_message(exc, redactor)), redactor, err=True)
        return EXIT_CONFIG
    settings = ctx.loaded.settings
    log = AuditLog(
        state_dir() / AUDIT_FILE_NAME,
        max_bytes=settings.audit_max_bytes,
        keep_files=settings.audit_keep_files,
        redactor=redactor,
        clock=SystemWallClock(),
    )
    limit = max(1, min(args.limit, MAX_LIMIT))
    entries = log.read_recent(limit, tool=args.tool)
    if args.json:
        emit(json.dumps([e.model_dump() for e in entries], ensure_ascii=False, indent=2), redactor)
        return 0
    if not entries:
        emit(t("audit.empty", ctx.lang), redactor)
        return 0
    emit(t("audit.title", ctx.lang, count=len(entries)), redactor)
    for entry in entries:
        result = entry.result_id or "-"
        emit(
            t("audit.line", ctx.lang, time=entry.ts, tool=entry.tool, event=entry.event, result=result),
            redactor,
        )
    return 0
