"""build_summary: fixed sections, honest content, keys and scalar fields only."""

import pytest

from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.setup.core.model import Outcome, StepId, StepResult
from feedhelm_mcp.setup.core.state import SetupState
from feedhelm_mcp.setup.core.steps_network import DoctorNote
from feedhelm_mcp.setup.core.summary import (
    EXPERIMENTAL_FEATURES,
    SECTION_ORDER,
    SummaryLine,
    build_summary,
)
from tests.fakes.setup_fakes import make_state

WORKING, ATTENTION, EXPERIMENTAL, LATER, NEXT = SECTION_ORDER


def res(step: StepId, outcome: Outcome, key: str, fix: str | None = None, **fields: object) -> StepResult:
    return StepResult(step, outcome, key, fields, fix_key=fix)


def good() -> list[StepResult]:
    return [
        res(StepId.PREREQUISITES, Outcome.DONE, "setup.prereq.ok"),
        res(StepId.REGISTER_CODE, Outcome.DONE, "setup.register.code.done"),
        res(StepId.CAPABILITIES, Outcome.DONE, "setup.capabilities.chosen", write_capabilities=("publish",)),
        res(StepId.APPROVAL, Outcome.DONE, "setup.approval.chosen", approval_mode="confirm"),
        res(StepId.CREDENTIALS, Outcome.DONE, "setup.credentials.present"),
        res(StepId.VERIFY, Outcome.DONE, "setup.verify.ok", username="example_account", media_count=3),
        res(StepId.DOCTOR, Outcome.DONE, "setup.doctor.ok", notes=()),
        res(StepId.RUNNER, Outcome.SKIPPED, "setup.runner.later"),
    ]


def section(lines: list[SummaryLine], key: str) -> list[SummaryLine]:
    return [line for line in lines if line.section_key == key]


def state() -> SetupState:
    return make_state()


def test_sections_are_fixed_and_ordered() -> None:
    lines = build_summary(good(), state())
    seen = [line.section_key for line in lines]
    assert seen == sorted(seen, key=SECTION_ORDER.index)
    assert set(seen) == set(SECTION_ORDER)


def test_working_now_lists_only_username_and_media_count() -> None:
    lines = section(build_summary(good(), state()), WORKING)
    assert [(line.message_key, dict(line.fields)) for line in lines] == [
        ("setup.summary.working.account", {"username": "example_account", "media_count": 3})
    ]


def test_working_now_says_nothing_verified_and_points_to_the_fix() -> None:
    results = [r for r in good() if r.step is not StepId.VERIFY]
    results.append(res(StepId.VERIFY, Outcome.FAILED, "setup.verify.failed", "fix.token_invalid"))
    (line,) = section(build_summary(results, state()), WORKING)
    assert line.message_key == "setup.summary.working.nothing_verified"
    assert line.fields["fix_key"] == "fix.token_invalid"
    assert "username" not in line.fields


@pytest.mark.parametrize(
    ("skip_key", "fix"),
    [
        ("setup.network.skipped_no_credentials", "setup.summary.fix.save_keys"),
        ("setup.network.skipped_dry_run", "setup.summary.fix.dry_run"),
    ],
)
def test_skipped_verify_points_to_the_matching_fix(skip_key: str, fix: str) -> None:
    results = [r for r in good() if r.step is not StepId.VERIFY]
    results.append(res(StepId.VERIFY, Outcome.SKIPPED, skip_key))
    (line,) = section(build_summary(results, state()), WORKING)
    assert line.fields["fix_key"] == fix


def test_needs_attention_lists_doctor_notes_and_manual_steps() -> None:
    note = DoctorNote(
        "permissions", "doctor.permissions.warn_read_tools", None, {"missing_read": "x=comments"}
    )
    results = good()
    results[6] = res(StepId.DOCTOR, Outcome.DONE, "setup.doctor.warnings", notes=(note,))
    results[1] = res(
        StepId.REGISTER_CODE,
        Outcome.NEEDS_PERSON,
        "setup.register.code.needs_person",
        command="claude mcp add",
    )
    results.append(
        res(
            StepId.REGISTER_DESKTOP,
            Outcome.DONE,
            "setup.register.desktop.done",
            hint_key="setup.register.desktop.restart_hint",
        )
    )
    results.append(res(StepId.CONFIG, Outcome.NEEDS_PERSON, "setup.config.manual_lines", lines="a = 1"))
    keys = [line.message_key for line in section(build_summary(results, state()), ATTENTION)]
    assert "doctor.permissions.warn_read_tools" in keys
    assert "setup.register.code.needs_person" in keys
    assert "setup.register.desktop.restart_hint" in keys
    assert "setup.config.manual_lines" in keys


def test_needs_attention_is_explicit_when_empty() -> None:
    (line,) = section(build_summary(good(), state()), ATTENTION)
    assert line.message_key == "setup.summary.attention.none"


def test_experimental_lists_every_feature_and_the_account_read_only_note() -> None:
    keys = [line.message_key for line in section(build_summary(good(), state()), EXPERIMENTAL)]
    assert all(key in keys for _, key in EXPERIMENTAL_FEATURES)
    assert "setup.summary.experimental.only_account_read" in keys
    assert len(EXPERIMENTAL_FEATURES) >= 6


def test_your_choices_lists_allowed_capabilities_and_approval() -> None:
    lines = section(build_summary(good(), state()), LATER)
    keys = [line.message_key for line in lines]
    assert keys == ["setup.summary.choices.allowed"]
    assert lines[0].fields == {"write_capabilities": "publish", "approval_mode": "confirm"}


def test_your_choices_with_no_capabilities_uses_the_none_message() -> None:
    results = good()
    results[2] = res(StepId.CAPABILITIES, Outcome.DONE, "setup.capabilities.chosen", write_capabilities=())
    lines = section(build_summary(results, state()), LATER)
    assert [line.message_key for line in lines] == ["setup.summary.choices.none"]
    assert lines[0].fields == {"approval_mode": "confirm"}


def test_no_summary_line_uses_a_later_key() -> None:
    for line in build_summary(good(), state()):
        assert not line.message_key.startswith("setup.summary.later"), line
        assert line.section_key != "setup.summary.section.coming_later"


def test_stored_choices_are_used_when_this_run_did_not_ask() -> None:
    stored = make_state(write_capabilities=("comments",), approval_mode="confirm")
    lines = section(build_summary([], stored), LATER)
    saved = next(line for line in lines if line.message_key == "setup.summary.choices.allowed")
    assert saved.fields["write_capabilities"] == "comments"


def test_next_step_all_good_asks_claude_to_check() -> None:
    (line,) = section(build_summary(good(), state()), NEXT)
    assert line.message_key == "setup.summary.next.ask_claude"


def test_next_step_is_the_one_thing_the_person_must_do() -> None:
    results = good()
    results[4] = res(
        StepId.CREDENTIALS, Outcome.NEEDS_PERSON, "setup.credentials.missing", token_command="feedhelm x"
    )
    (line,) = section(build_summary(results, state()), NEXT)
    assert line.message_key == "setup.credentials.missing"
    assert line.fields["token_command"] == "feedhelm x"


def test_lock_is_the_next_step_with_the_lock_fix() -> None:
    results = good()
    results[5] = res(
        StepId.VERIFY, Outcome.FAILED, "setup.verify.locked", "fix.account_locked", locked=True, minutes=20
    )
    (line,) = section(build_summary(results, state()), NEXT)
    assert line.message_key == "setup.verify.locked"
    assert line.fields["fix_key"] == "fix.account_locked" and line.fields["minutes"] == 20


def test_every_key_exists_in_both_languages_and_fields_are_scalars() -> None:
    scenarios = [good(), [], [res(StepId.VERIFY, Outcome.FAILED, "setup.verify.failed", "fix.token_invalid")]]
    for results in scenarios:
        for line in build_summary(results, state()):
            for key in (line.section_key, line.message_key, line.fields.get("fix_key")):
                if key is not None:
                    assert key in MESSAGES, key
                    assert MESSAGES[key]["pt-BR"] and MESSAGES[key]["pt-BR"] != MESSAGES[key]["en"], key  # type: ignore[index]
            assert all(isinstance(v, str | int | bool) for v in line.fields.values()), line


def test_summary_never_claims_anything_was_or_will_be_posted() -> None:
    texts = " ".join(MESSAGES[k]["en"] for k in MESSAGES if k.startswith("setup.summary.choices"))
    assert "will post" not in texts and "was posted" not in texts


def test_comments_dms_and_publishing_are_no_longer_called_planned() -> None:
    for key in (
        "setup.summary.experimental.moderation",
        "setup.summary.experimental.messages",
        "setup.summary.experimental.publishing",
    ):
        en, pt = MESSAGES[key]["en"], MESSAGES[key]["pt-BR"]
        assert "later version" not in en and "versão futura" not in pt, key
        assert "experimental" in en.lower() and "experiment" in pt.lower(), key
    messages = MESSAGES["setup.summary.experimental.messages"]["en"]
    assert "turned on" in messages and "reading" in messages and "answering" in messages
    assert "later version" not in MESSAGES["setup.summary.experimental.scheduling"]["en"]
    assert "versão futura" not in MESSAGES["setup.summary.experimental.scheduling"]["pt-BR"]
