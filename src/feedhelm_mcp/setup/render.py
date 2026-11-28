"""Turn setup results and the summary (keys and fields) into plain lines in the person's language.

With the prompter, this is the only place in the setup package that uses the message catalog.
Each fix text is shown once per run, however many results point to it.
"""

from collections.abc import Mapping, Sequence
from typing import Final

from feedhelm_mcp.i18n.catalog import MESSAGES, Lang, t
from feedhelm_mcp.setup.core.model import Outcome, StepResult
from feedhelm_mcp.setup.core.summary import SummaryLine

INDENT: Final = "  "
DEFAULT_MINUTES: Final = 15
STATUS_KEYS: Final[Mapping[Outcome, str]] = {
    Outcome.DONE: "setup.render.status.done",
    Outcome.SKIPPED: "setup.render.status.skipped",
    Outcome.NEEDS_PERSON: "setup.render.status.needs_person",
    Outcome.FAILED: "setup.render.status.failed",
    Outcome.UNCHANGED: "setup.render.status.unchanged",
}


def _display(fields: Mapping[str, object]) -> dict[str, object]:
    shown: dict[str, object] = {}
    for name, value in fields.items():
        if isinstance(value, str | int):
            shown[name] = value
        elif isinstance(value, tuple | list) and all(isinstance(item, str) for item in value):
            shown[name] = ", ".join(value) or "-"
    shown.setdefault("minutes", DEFAULT_MINUTES)
    return shown


def _extras(fields: Mapping[str, object], fix_key: str | None, lang: Lang, seen: set[str]) -> list[str]:
    """Lines for any field naming another message (hints, notes) and the fix, once per run."""
    lines: list[str] = []
    for name, value in fields.items():
        if name.endswith("_key") and name != "fix_key" and isinstance(value, str) and value in MESSAGES:
            lines.append(INDENT + t(value, lang, **fields))
    fix = fix_key or (fields.get("fix_key") if isinstance(fields.get("fix_key"), str) else None)
    if isinstance(fix, str) and fix not in seen:
        seen.add(fix)
        lines.append(INDENT + t(fix, lang, **fields))
    return lines


def render_results(results: Sequence[StepResult], summary: Sequence[SummaryLine], lang: Lang) -> list[str]:
    seen: set[str] = set()
    lines = [t("setup.render.title", lang)]
    for result in results:
        shown = _display(result.fields)
        status = t(STATUS_KEYS[result.outcome], lang)
        lines.append(f"[{status}] {t(result.message_key, lang, **shown)}")
        lines += _extras(shown, result.fix_key, lang, seen)
    current = ""
    for line in summary:
        if line.section_key != current:
            current = line.section_key
            lines += ["", t(current, lang)]
        shown = _display(line.fields)
        lines.append(f"- {t(line.message_key, lang, **shown)}")
        lines += _extras(shown, None, lang, seen)
    return lines
