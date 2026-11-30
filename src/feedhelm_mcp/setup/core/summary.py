"""The closing summary as data: fixed sections, message keys and scalar fields only. Pure.

Honesty rules: only what was verified just now is listed as working; everything that was
never tried on a real account is listed as experimental; the person's saved choices (what
may change their account, and how approval works) are shown under "Your choices".
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from feedhelm_mcp.setup.core.model import Outcome, StepId, StepResult
from feedhelm_mcp.setup.core.state import SetupState, chosen_settings
from feedhelm_mcp.setup.core.steps_network import DoctorNote

WORKING_NOW: Final = "setup.summary.section.working_now"
NEEDS_ATTENTION: Final = "setup.summary.section.needs_attention"
EXPERIMENTAL: Final = "setup.summary.section.experimental"
YOUR_CHOICES: Final = "setup.summary.section.your_choices"
NEXT_STEP: Final = "setup.summary.section.next_step"
SECTION_ORDER: Final = (WORKING_NOW, NEEDS_ATTENTION, EXPERIMENTAL, YOUR_CHOICES, NEXT_STEP)

# Update this one list as features are tried live; only the account read was.
EXPERIMENTAL_FEATURES: Final = (
    ("comments_read", "setup.summary.experimental.comments"),
    ("insights_read", "setup.summary.experimental.insights"),
    ("publishing", "setup.summary.experimental.publishing"),
    ("scheduling", "setup.summary.experimental.scheduling"),
    ("autoreply", "setup.summary.experimental.autoreply"),
    ("comment_moderation", "setup.summary.experimental.moderation"),
    ("direct_messages", "setup.summary.experimental.messages"),
)

SKIPPED_VERIFY_FIXES: Final[Mapping[str, str]] = {
    "setup.network.skipped_no_credentials": "setup.summary.fix.save_keys",
    "setup.network.skipped_dry_run": "setup.summary.fix.dry_run",
}
PROBLEMS: Final = (Outcome.NEEDS_PERSON, Outcome.FAILED)


@dataclass(frozen=True)
class SummaryLine:
    section_key: str
    message_key: str
    fields: Mapping[str, object]


def _scalars(fields: Mapping[str, object]) -> dict[str, object]:
    return {k: v for k, v in fields.items() if isinstance(v, str | int | bool)}


def _line(section: str, key: str, fields: Mapping[str, object] | None = None) -> SummaryLine:
    return SummaryLine(section, key, dict(fields or {}))


def _with_fix(result: StepResult) -> dict[str, object]:
    fields = _scalars(result.fields)
    if result.fix_key:
        fields["fix_key"] = result.fix_key
    return fields


def _working(verify: StepResult | None) -> list[SummaryLine]:
    if verify is not None and verify.outcome is Outcome.DONE:
        return [_line(WORKING_NOW, "setup.summary.working.account", _scalars(verify.fields))]
    fix = "setup.summary.fix.finish_setup"
    if verify is not None:
        fix = verify.fix_key or SKIPPED_VERIFY_FIXES.get(verify.message_key, "setup.summary.fix.see_below")
    return [_line(WORKING_NOW, "setup.summary.working.nothing_verified", {"fix_key": fix})]


def _notes(result: StepResult) -> list[DoctorNote]:
    notes = result.fields.get("notes", ())
    return [n for n in notes if isinstance(n, DoctorNote)] if isinstance(notes, tuple) else []


def _attention(results: Sequence[StepResult]) -> list[SummaryLine]:
    lines: list[SummaryLine] = []
    for result in results:
        if result.outcome in PROBLEMS:
            lines.append(_line(NEEDS_ATTENTION, result.message_key, _with_fix(result)))
        if result.step is StepId.MEDIA and result.message_key == "setup.media.not_configured":
            lines.append(_line(NEEDS_ATTENTION, "setup.summary.media.not_configured"))
        hint = result.fields.get("hint_key")
        if isinstance(hint, str):
            lines.append(_line(NEEDS_ATTENTION, hint))
        for note in _notes(result):
            fields: dict[str, object] = dict(note.fields)
            if note.fix_key:
                fields["fix_key"] = note.fix_key
            lines.append(_line(NEEDS_ATTENTION, note.message_key, fields))
    return lines or [_line(NEEDS_ATTENTION, "setup.summary.attention.none")]


def _experimental() -> list[SummaryLine]:
    lines = [_line(EXPERIMENTAL, key) for _, key in EXPERIMENTAL_FEATURES]
    return [*lines, _line(EXPERIMENTAL, "setup.summary.experimental.only_account_read")]


def _choices(state: SetupState, results: Sequence[StepResult]) -> list[SummaryLine]:
    chosen = chosen_settings(state, results)
    capabilities = chosen["write_capabilities"]
    approval = {"approval_mode": str(chosen["approval_mode"])}
    if capabilities:
        fields = {**approval, "write_capabilities": ",".join(capabilities)}
        return [_line(YOUR_CHOICES, "setup.summary.choices.allowed", fields)]
    return [_line(YOUR_CHOICES, "setup.summary.choices.none", approval)]


def _next(results: Sequence[StepResult]) -> list[SummaryLine]:
    for result in results:
        if result.outcome in PROBLEMS:
            return [_line(NEXT_STEP, result.message_key, _with_fix(result))]
    return [_line(NEXT_STEP, "setup.summary.next.ask_claude")]


def build_summary(results: Sequence[StepResult], state: SetupState) -> list[SummaryLine]:
    verify = next((r for r in results if r.step is StepId.VERIFY), None)
    return [
        *_working(verify),
        *_attention(results),
        *_experimental(),
        *_choices(state, results),
        *_next(results),
    ]
