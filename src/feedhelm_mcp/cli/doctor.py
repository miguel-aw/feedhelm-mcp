"""`doctor`: run the diagnostics and print a plain-language checklist. Never prints a secret."""

import argparse
from typing import Final

from feedhelm_mcp.cli import runtime
from feedhelm_mcp.cli.credentials import SECRET_NAMES
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.cli.verify import DEFAULT_WAIT_MINUTES, EXIT_CONFIG
from feedhelm_mcp.config.settings import ConfigError
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.services.doctor import CheckResult, CheckStatus, DoctorReport

STATUS_KEYS: Final = {
    CheckStatus.PASS: "doctor.status.pass",
    CheckStatus.WARN: "doctor.status.warn",
    CheckStatus.FAIL: "doctor.status.fail",
    CheckStatus.SKIP: "doctor.status.skip",
    CheckStatus.INFO: "doctor.status.info",
}
SOURCE_KEYS: Final = {
    "cli": "common.source.cli",
    "env": "common.source.env",
    "dotenv": "common.source.dotenv",
    "toml": "common.source.toml",
    "keyring": "common.source.keyring",
    "default": "common.source.default",
}
AREA_KEYS: Final = {
    "comments": "doctor.permissions.area.comments",
    "insights": "doctor.permissions.area.insights",
    "publishing": "doctor.permissions.area.publishing",
}
FILE_FIELDS: Final = frozenset({"config_file", "config_file_found", "env_file", "env_file_found"})
DEFAULT_PERMISSION: Final = "instagram_basic"
INDENT: Final = "  "


def _source_name(value: str, lang: Lang) -> str:
    key = SOURCE_KEYS.get(value)
    return t(key, lang) if key else value


def _read_tools_text(raw: str, lang: Lang) -> str:
    """Turn "permission=area,..." into "permission (area in the person's language), ..."."""
    parts: list[str] = []
    for item in raw.split(","):
        name, _, area = item.partition("=")
        parts.append(f"{name} ({(t(AREA_KEYS[area], lang) if area in AREA_KEYS else area)})")
    return ", ".join(parts)


def _bucket_command_name(secret_name: str) -> str:
    """The `credentials set` argument for a bucket secret, so the fix can name the command."""
    for command, name in SECRET_NAMES.items():
        if name == secret_name:
            return command
    return secret_name


def _display_fields(check: CheckResult, lang: Lang) -> dict[str, object]:
    fields: dict[str, object] = dict(check.fields)
    for name in ("source", "secret_source"):
        if isinstance(fields.get(name), str):
            fields[name] = _source_name(str(fields[name]), lang)
    if isinstance(fields.get("shadowed"), str):
        fields["shadowed"] = ", ".join(_source_name(p, lang) for p in str(fields["shadowed"]).split(","))
    if check.id == "config_sources":
        fields["sources"] = ", ".join(
            f"{name}: {_source_name(str(value), lang)}"
            for name, value in check.fields.items()
            if name not in FILE_FIELDS
        )
    if isinstance(fields.get("missing_read"), str):
        fields["missing_read"] = _read_tools_text(str(fields["missing_read"]), lang)
    if isinstance(fields.get("missing_bucket"), str):
        fields["missing_bucket"] = ", ".join(
            _bucket_command_name(n) for n in str(fields["missing_bucket"]).split(",")
        )
    fields.setdefault("minutes", DEFAULT_WAIT_MINUTES)
    fields.setdefault("permission", DEFAULT_PERMISSION)
    return fields


def _count(one_key: str, other_key: str, n: int, lang: Lang) -> str:
    return t(one_key if n == 1 else other_key, lang, n=n)


def render_doctor(report: DoctorReport, lang: Lang) -> list[str]:
    lines = [t("doctor.title", lang)]
    for check in report.checks:
        fields = _display_fields(check, lang)
        label = t(STATUS_KEYS[check.status], lang)
        lines.append(f"[{label}] {t(check.message_key, lang, **fields)}")
        if check.fix_key is not None:
            lines.append(f"{INDENT}{t('doctor.how_to_fix', lang)} {t(check.fix_key, lang, **fields)}")
        lines.extend(f"{INDENT}{t(note, lang)}" for note in check.note_keys)
        if check.support_details:
            lines.append(INDENT + t("common.support_details", lang, details=check.support_details))
    fails = sum(1 for c in report.checks if c.status is CheckStatus.FAIL)
    warns = sum(1 for c in report.checks if c.status is CheckStatus.WARN)
    if fails or warns:
        lines.append(
            t(
                "doctor.summary",
                lang,
                problems=_count("doctor.count.problem.one", "doctor.count.problem.other", fails, lang),
                warnings=_count("doctor.count.warning.one", "doctor.count.warning.other", warns, lang),
            )
        )
    else:
        lines.append(t("doctor.all_good", lang))
    return lines


async def cmd_doctor(args: argparse.Namespace, redactor: Redactor) -> int:
    try:
        ctx = runtime.load_cli_context(args, redactor)
    except ConfigError as exc:
        lang = resolve_language(getattr(args, "lang", None) or "auto")
        emit(t("common.config_error", lang, detail=safe_message(exc, redactor)), redactor, err=True)
        return EXIT_CONFIG
    report = await runtime.doctor_with(ctx, redactor)
    for line in render_doctor(report, ctx.lang):
        emit(line, redactor)
    return report.exit_code
