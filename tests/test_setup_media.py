"""The optional media storage stage of setup: presence flags in, message keys out, no network."""

from dataclasses import replace

import pytest

from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.setup.core.model import Outcome, StepId
from feedhelm_mcp.setup.core.plan import run_setup
from feedhelm_mcp.setup.core.steps_media import MEDIA_COMMANDS, missing_commands, step_media
from feedhelm_mcp.setup.core.summary import NEEDS_ATTENTION, build_summary
from tests.fakes.setup_fakes import FakePrompter, make_choices
from tests.test_setup_plan import by, happy, make_ports

NONE = {name: False for name in MEDIA_COMMANDS}
ALL = {name: True for name in MEDIA_COMMANDS}
PARTIAL = {**ALL, "s3-secret-access-key": False, "s3-bucket": False}


def never() -> bool:
    raise AssertionError("must not ask")


def test_five_commands_match_the_credential_names() -> None:
    from feedhelm_mcp.cli.credentials import SECRET_NAMES
    from feedhelm_mcp.publish.bucket import BUCKET_SECRET_NAMES

    assert {SECRET_NAMES[c] for c in MEDIA_COMMANDS} == set(BUCKET_SECRET_NAMES)


def test_missing_commands_lists_only_absent_values_in_order() -> None:
    assert missing_commands(PARTIAL) == ("s3-secret-access-key", "s3-bucket")
    assert missing_commands({}) == MEDIA_COMMANDS


def test_all_saved_is_unchanged_and_asks_nothing() -> None:
    result = step_media(ALL, assume_yes=False, consent=never)
    assert (result.outcome, result.message_key) == (Outcome.UNCHANGED, "setup.media.configured")


def test_partial_names_the_missing_commands_and_asks_nothing() -> None:
    result = step_media(PARTIAL, assume_yes=False, consent=never)
    assert result.outcome is Outcome.NEEDS_PERSON
    assert result.message_key == "setup.media.partial"
    assert result.fields["missing"] == "s3-secret-access-key, s3-bucket"
    assert result.fix_key == "setup.media.fix.partial"


def test_a_no_or_yes_defaults_skips_with_url_publishing_note() -> None:
    declined = step_media(NONE, assume_yes=False, consent=lambda: False)
    unattended = step_media(NONE, assume_yes=True, consent=never)
    for result in (declined, unattended):
        assert (result.outcome, result.message_key) == (Outcome.SKIPPED, "setup.media.not_configured")
    assert "public links" in MESSAGES["setup.media.not_configured"]["en"]


def test_a_yes_points_to_the_guided_stage_and_changes_nothing() -> None:
    result = step_media(NONE, assume_yes=False, consent=lambda: True)
    assert (result.outcome, result.message_key) == (Outcome.NEEDS_PERSON, "setup.media.guide")
    text = MESSAGES["setup.media.guide"]["en"]
    assert "--from-clipboard" in text and "r2.dev" in text and "custom domain" in text


def test_question_is_honest_about_cost_and_card() -> None:
    text = MESSAGES["setup.media.question"]["en"].lower()
    for phrase in ("free tier", "no spending cap", "payment card", "you decide"):
        assert phrase in text, phrase


async def test_the_stage_is_not_offered_when_the_shell_gives_no_presence() -> None:
    outcome = await run_setup(make_ports(happy()), make_choices())
    assert StepId.MEDIA not in [r.step for r in outcome.results]


async def test_the_plan_asks_once_after_the_meta_stage_and_a_no_is_not_a_problem() -> None:
    ports = replace(make_ports([*happy(), False]), media_presence=lambda: NONE)
    outcome = await run_setup(ports, make_choices())
    assert [r.step for r in outcome.results][-2:] == [StepId.RUNNER, StepId.MEDIA]
    media = by(outcome, StepId.MEDIA)
    assert media.outcome is Outcome.SKIPPED
    assert isinstance(ports.prompter, FakePrompter)
    assert ports.prompter.asked.count("setup.media.question") == 1
    keys = [line.message_key for line in outcome.summary if line.section_key == NEEDS_ATTENTION]
    assert "setup.summary.media.not_configured" in keys


async def test_a_yes_makes_the_run_need_the_person_without_writing_anything() -> None:
    ports = replace(make_ports([*happy(), True]), media_presence=lambda: NONE)
    outcome = await run_setup(ports, make_choices())
    assert by(outcome, StepId.MEDIA).message_key == "setup.media.guide"
    assert outcome.exit_code == 3


async def test_fully_saved_values_are_reported_without_a_question() -> None:
    ports = replace(make_ports(happy()), media_presence=lambda: ALL)
    outcome = await run_setup(ports, make_choices())
    assert by(outcome, StepId.MEDIA).message_key == "setup.media.configured"
    assert isinstance(ports.prompter, FakePrompter)
    assert "setup.media.question" not in ports.prompter.asked


def test_summary_stays_free_of_values_for_a_partial_state() -> None:
    result = step_media(PARTIAL, assume_yes=True, consent=never)
    lines = build_summary([result], make_ports().state)
    attention = [line for line in lines if line.section_key == NEEDS_ATTENTION]
    assert attention[0].message_key == "setup.media.partial"
    assert "missing" in attention[0].fields


@pytest.mark.parametrize("lang", ["en", "pt-BR"])
def test_every_media_key_has_both_languages(lang: str) -> None:
    keys = [k for k in MESSAGES if k.startswith(("setup.media.", "setup.summary.media."))]
    assert len(keys) >= 7
    assert all(MESSAGES[k][lang] for k in keys)
