"""`verify`: show whether the connection works, in plain language. Never prints a secret."""

import argparse
from typing import Final

from feedhelm_mcp.cli import runtime
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.config.settings import ConfigError
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.services.account import VerifyReport

EXIT_ERROR: Final = 1
EXIT_CONFIG: Final = 2
DEFAULT_WAIT_MINUTES: Final = 15

MISSING_KEYS: Final = {
    "access_token": "verify.missing.access_token",
    "app_secret": "verify.missing.app_secret",
    "app_id": "verify.missing.app_id",
    "ig_user_id": "verify.missing.ig_user_id",
}
SOURCE_KEYS: Final = {
    "env": "common.source.env",
    "keyring": "common.source.keyring",
    "dotenv": "common.source.dotenv",
}


def render_verify(report: VerifyReport, lang: Lang) -> list[str]:
    lines = [t("verify.title", lang)]
    if report.token_source in SOURCE_KEYS:
        source = t(SOURCE_KEYS[report.token_source], lang)
        lines.append(t("verify.token_source", lang, source=source))
    for name in report.missing:
        lines.append(t(MISSING_KEYS[name], lang))
    if report.token_valid is not None:
        lines.append(t("verify.token_valid" if report.token_valid else "verify.token_invalid", lang))
    if report.token_valid:
        if report.never_expires:
            lines.append(t("verify.never_expires", lang))
        elif report.expires_at is not None:
            lines.append(
                t("verify.expires_on", lang, date=report.expires_at.date().isoformat(), days=report.days_left)
            )
        if report.data_access_expires_at is not None:
            lines.append(
                t("verify.data_access_expires", lang, date=report.data_access_expires_at.date().isoformat())
            )
        if report.scopes:
            lines.append(t("verify.permissions", lang, permissions=", ".join(report.scopes)))
        if report.app_id:
            lines.append(t("verify.app_id", lang, app_id=report.app_id))
        if report.app_id_matches is False:
            lines.append(t("verify.app_id_mismatch", lang, app_id=report.app_id))
    if report.username is not None:
        lines.append(t("verify.account", lang, username=report.username, media_count=report.media_count))
    if report.hint_key is not None:
        lines.append(
            t(
                report.hint_key,
                lang,
                minutes=report.retry_after_minutes or DEFAULT_WAIT_MINUTES,
                permission="instagram_basic",
            )
        )
        if report.support_details:
            lines.append(t("common.support_details", lang, details=report.support_details))
    if not report.ok:
        lines.append(t("verify.next_doctor", lang))
    return lines


async def cmd_verify(args: argparse.Namespace, redactor: Redactor) -> int:
    try:
        ctx = runtime.load_cli_context(args, redactor)
    except ConfigError as exc:
        lang = resolve_language(getattr(args, "lang", None) or "auto")
        emit(t("common.config_error", lang, detail=safe_message(exc, redactor)), redactor, err=True)
        return EXIT_CONFIG
    report = await runtime.verify_with(ctx, redactor)
    for line in render_verify(report, ctx.lang):
        emit(line, redactor)
    notice = runtime.halt_notice(ctx.lang)
    if notice is not None:
        emit(notice, redactor)
    return 0 if report.ok else EXIT_ERROR
