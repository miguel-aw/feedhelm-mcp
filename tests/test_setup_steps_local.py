"""Local (no network) setup steps: prerequisites, language, capabilities, approval, ids, credentials gate.

Every step is a pure function over fakes; none of them ever sees a secret value.
"""

from collections.abc import Mapping
from pathlib import Path

import pytest

from feedhelm_mcp.setup.core.model import Outcome, StepId
from feedhelm_mcp.setup.core.steps_local import (
    step_approval,
    step_capabilities,
    step_credentials_gate,
    step_ids,
    step_language,
    step_prerequisites,
    step_timezone,
)
from tests.fakes.setup_fakes import FakeEnvironment, FakeFs, FakePrompter, make_choices, make_state

HOME = Path("/fake-home")
DESKTOP_DIR = HOME / "Library" / "Application Support" / "Claude"
TOKEN_SHAPED = "EAAB" + "x" * 40  # a runtime-built canary shaped like an access token


def prereq(env: FakeEnvironment | None = None, fs: FakeFs | None = None, **kw: object):  # type: ignore[no-untyped-def]
    choices = kw.pop("choices", make_choices(assume_yes=True))
    return step_prerequisites(
        env or FakeEnvironment(),
        fs or FakeFs(),
        choices,  # type: ignore[arg-type]
        python_version=kw.pop("python_version", (3, 12)),  # type: ignore[arg-type]
        keyring_status=str(kw.pop("keyring_status", "available")),
    )


# --- prerequisites ---


def test_prerequisites_report_everything_without_network() -> None:
    fs = FakeFs({DESKTOP_DIR / "x.json": b"{}"})
    env = FakeEnvironment(which_table={"claude": "/usr/bin/claude"})
    out = prereq(env, fs)
    assert out.result.step is StepId.PREREQUISITES
    assert out.result.outcome is Outcome.DONE
    fields = out.result.fields
    assert fields["claude"] is True and fields["desktop"] is True
    assert fields["executable"] == "/abs/venv/bin/python"
    assert fields["keyring"] == "available"
    assert fields["python"] == "3.12"


def test_executable_order_uses_uvx_when_nothing_is_installed() -> None:
    env = FakeEnvironment(which_table={"uvx": "/opt/bin/uvx"})
    out = prereq(env)
    assert out.choice is not None
    assert out.choice.kind == "uvx"
    assert out.choice.path == "/opt/bin/uvx"
    assert out.result.fields["executable_kind"] == "uvx"


def test_executable_order_falls_back_to_python_module_without_uvx() -> None:
    out = prereq(FakeEnvironment())
    assert out.choice is not None
    assert out.choice.kind == "python_module"
    assert out.choice.path == "/abs/venv/bin/python"


def test_installed_binary_wins() -> None:
    env = FakeEnvironment(which_table={"feedhelm": "/opt/bin/feedhelm"})
    out = prereq(env)
    assert out.choice is not None and out.choice.kind == "installed"
    assert out.result.fields["executable"] == "/opt/bin/feedhelm"


def test_old_python_fails_with_fix_key() -> None:
    out = prereq(python_version=(3, 11))
    assert out.result.outcome is Outcome.FAILED
    assert out.result.message_key == "setup.prereq.python_old"
    assert out.result.fix_key == "setup.prereq.python_old_fix"


def test_missing_claude_is_not_an_error() -> None:
    out = prereq(FakeEnvironment())
    assert out.result.outcome is Outcome.DONE
    assert out.result.fields["claude"] is False


def test_missing_desktop_dir_is_not_an_error() -> None:
    out = prereq(FakeEnvironment(), FakeFs())
    assert out.result.outcome is Outcome.DONE
    assert out.result.fields["desktop"] is False


def test_non_tty_without_assume_yes_needs_a_person() -> None:
    out = prereq(FakeEnvironment(is_tty=False), choices=make_choices(assume_yes=False))
    assert out.result.outcome is Outcome.NEEDS_PERSON
    assert out.result.message_key == "setup.prereq.need_terminal"


def test_non_tty_with_assume_yes_continues() -> None:
    out = prereq(FakeEnvironment(is_tty=False), choices=make_choices(assume_yes=True))
    assert out.result.outcome is Outcome.DONE


def test_relative_executable_fails() -> None:
    out = prereq(FakeEnvironment(executable="python"))
    assert out.result.outcome is Outcome.FAILED
    assert out.result.message_key == "setup.prereq.executable_relative"
    assert out.choice is None


# --- language ---


def test_language_question_is_bilingual_and_defaults_to_detected() -> None:
    prompter = FakePrompter(["pt-BR"])
    result = step_language(prompter, make_choices(), make_state(), "pt-BR")
    assert prompter.asked == ["setup.language.question"]
    assert prompter.defaults["setup.language.question"] == "pt-BR"
    assert result.fields["language"] == "pt-BR"
    assert result.outcome is Outcome.DONE


def test_language_answer_is_returned_for_persistence() -> None:
    result = step_language(FakePrompter(["en"]), make_choices(), make_state(), "pt-BR")
    assert result.fields["language"] == "en"


def test_lang_flag_skips_the_question() -> None:
    prompter = FakePrompter()
    result = step_language(prompter, make_choices(language="en"), make_state(), "pt-BR")
    assert prompter.asked == []
    assert result.fields["language"] == "en"


def test_assume_yes_uses_detected_language() -> None:
    prompter = FakePrompter()
    result = step_language(prompter, make_choices(assume_yes=True), make_state(), "pt-BR")
    assert prompter.asked == []
    assert result.fields["language"] == "pt-BR"


def test_chosen_language_is_applied_to_the_following_prompts() -> None:
    for choices, answers in (
        (make_choices(), ["en"]),
        (make_choices(language="en"), []),
        (make_choices(assume_yes=True), []),
    ):
        prompter = FakePrompter(answers)
        step_language(prompter, choices, make_state(), "en")
        assert prompter.language == "en"


def test_assume_yes_keeps_stored_language() -> None:
    state = make_state(language="en")
    result = step_language(FakePrompter(), make_choices(assume_yes=True), state, "pt-BR")
    assert result.fields["language"] == "en"
    assert result.outcome is Outcome.UNCHANGED


# --- capabilities ---


def test_capabilities_default_to_none() -> None:
    prompter = FakePrompter([False, False, False, False])
    result = step_capabilities(prompter, make_choices(), make_state())
    assert result.fields["write_capabilities"] == ()
    assert len(prompter.asked) == 4
    assert result.fields["none_default_key"] == "setup.capabilities.none_default"
    assert result.fields["later_note_key"] == "setup.capabilities.later_note"


def test_capabilities_collects_yes_answers_in_vocabulary_order() -> None:
    prompter = FakePrompter([True, False, True, False])
    result = step_capabilities(prompter, make_choices(), make_state())
    assert result.fields["write_capabilities"] == ("publish", "messages")


def test_capabilities_assume_yes_keeps_stored() -> None:
    prompter = FakePrompter()
    result = step_capabilities(
        prompter, make_choices(assume_yes=True), make_state(write_capabilities=("comments",))
    )
    assert prompter.asked == []
    assert result.fields["write_capabilities"] == ("comments",)
    assert result.outcome is Outcome.UNCHANGED
    assert result.fields["later_note_key"] == "setup.capabilities.later_note"


def test_capabilities_assume_yes_defaults_to_none() -> None:
    result = step_capabilities(FakePrompter(), make_choices(assume_yes=True), make_state())
    assert result.fields["write_capabilities"] == ()


# --- approval ---


def test_approval_choice() -> None:
    prompter = FakePrompter(["confirm"])
    result = step_approval(prompter, make_choices(), make_state())
    assert result.fields["approval_mode"] == "confirm"
    assert result.outcome is Outcome.DONE
    assert {"setup.approval.intro", "setup.approval.auto", "setup.approval.confirm"} <= set(prompter.said)


def test_approval_default_is_auto_and_assume_yes_keeps_current() -> None:
    result = step_approval(FakePrompter(), make_choices(assume_yes=True), make_state())
    assert result.fields["approval_mode"] == "auto"
    kept = step_approval(FakePrompter(), make_choices(assume_yes=True), make_state(approval_mode="confirm"))
    assert kept.fields["approval_mode"] == "confirm"
    assert kept.outcome is Outcome.UNCHANGED


# --- ids ---


def test_ids_accept_digits() -> None:
    result = step_ids(FakePrompter(["123456", "987654321"]), make_choices(), make_state())
    assert result.outcome is Outcome.DONE
    assert result.fields["app_id"] == "123456"
    assert result.fields["ig_user_id"] == "987654321"


def test_ids_blank_keeps_current() -> None:
    state = make_state(app_id="111", ig_user_id="222")
    result = step_ids(FakePrompter(["", ""]), make_choices(), state)
    assert result.fields["app_id"] == "111" and result.fields["ig_user_id"] == "222"
    assert result.outcome is Outcome.UNCHANGED


def test_ids_non_digit_reasks_then_accepts() -> None:
    prompter = FakePrompter(["abc", "123", "456"])
    result = step_ids(prompter, make_choices(), make_state())
    assert result.fields["app_id"] == "123"
    assert "setup.ids.invalid" in prompter.said


def test_ids_give_up_after_three_attempts() -> None:
    result = step_ids(FakePrompter(["a", "b", "c"]), make_choices(), make_state())
    assert result.outcome is Outcome.NEEDS_PERSON
    assert result.message_key == "setup.ids.gave_up"
    assert result.fields["which"] == "app_id"


def test_token_shaped_input_is_rejected_and_never_echoed() -> None:
    prompter = FakePrompter([TOKEN_SHAPED, "123", "456"])
    result = step_ids(prompter, make_choices(), make_state())
    assert "setup.ids.looks_like_token" in prompter.said
    assert TOKEN_SHAPED not in repr(result)
    assert TOKEN_SHAPED not in repr(prompter.said) + repr(prompter.asked)
    assert result.fields["app_id"] == "123"


def test_long_digit_string_is_treated_as_token_shaped() -> None:
    prompter = FakePrompter(["1" * 40, "", ""])
    step_ids(prompter, make_choices(), make_state(app_id="5", ig_user_id="6"))
    assert "setup.ids.looks_like_token" in prompter.said


def test_ids_assume_yes_keeps_stored_without_asking() -> None:
    prompter = FakePrompter()
    result = step_ids(prompter, make_choices(assume_yes=True), make_state(app_id="1", ig_user_id="2"))
    assert prompter.asked == []
    assert result.outcome is Outcome.UNCHANGED


def test_ids_assume_yes_missing_needs_a_person() -> None:
    result = step_ids(FakePrompter(), make_choices(assume_yes=True), make_state())
    assert result.outcome is Outcome.NEEDS_PERSON
    assert result.message_key == "setup.ids.missing"


def test_ids_from_choices_skip_the_question() -> None:
    prompter = FakePrompter()
    result = step_ids(prompter, make_choices(app_id="7", ig_user_id="8"), make_state())
    assert prompter.asked == []
    assert result.fields["app_id"] == "7"


# --- credentials gate ---


class Presence:
    """A presence source with scripted successive answers and a call counter."""

    def __init__(self, *answers: Mapping[str, bool]) -> None:
        self._answers = list(answers)
        self.calls = 0

    def __call__(self) -> Mapping[str, bool]:
        self.calls += 1
        return self._answers[min(self.calls, len(self._answers)) - 1]


BOTH = {"access_token": True, "app_secret": True}
NONE_YET = {"access_token": False, "app_secret": False}


def test_gate_passes_when_both_present() -> None:
    prompter = FakePrompter()
    presence = Presence(BOTH)
    result = step_credentials_gate(prompter, FakeEnvironment(), make_choices(), presence)
    assert result.outcome is Outcome.DONE
    assert prompter.asked == [] and presence.calls == 1


def test_gate_shows_commands_waits_once_and_rereads_once() -> None:
    prompter = FakePrompter()
    presence = Presence(NONE_YET, BOTH)
    result = step_credentials_gate(prompter, FakeEnvironment(), make_choices(), presence)
    assert prompter.asked == ["setup.credentials.press_enter"]
    assert presence.calls == 2
    assert result.outcome is Outcome.DONE


def test_gate_still_missing_needs_person_with_exact_commands() -> None:
    prompter = FakePrompter()
    presence = Presence(NONE_YET, {"access_token": True, "app_secret": False})
    result = step_credentials_gate(prompter, FakeEnvironment(), make_choices(), presence)
    assert presence.calls == 2
    assert result.outcome is Outcome.NEEDS_PERSON
    assert result.fields["token_command"] == "feedhelm credentials set token"
    assert result.fields["secret_command"] == "feedhelm credentials set app-secret"
    assert result.fields["skill_name"] == "feedhelm-connect"
    assert str(result.fields["bundle_path"]).endswith("feedhelm-connect-bundle.md")
    assert result.fields["missing"] == "app_secret"
    assert "setup.credentials.missing" in prompter.said


def test_gate_does_not_wait_when_assume_yes_or_no_terminal() -> None:
    for env, choices in (
        (FakeEnvironment(), make_choices(assume_yes=True)),
        (FakeEnvironment(is_tty=False), make_choices(assume_yes=True)),
    ):
        prompter = FakePrompter()
        presence = Presence(NONE_YET)
        result = step_credentials_gate(prompter, env, choices, presence)
        assert prompter.asked == [] and presence.calls == 1
        assert result.outcome is Outcome.NEEDS_PERSON


@pytest.mark.parametrize("which", ["access_token", "app_secret"])
def test_gate_blocks_when_any_one_is_missing(which: str) -> None:
    present = dict(BOTH)
    present[which] = False
    result = step_credentials_gate(
        FakePrompter(), FakeEnvironment(), make_choices(assume_yes=True), Presence(present)
    )
    assert result.outcome is Outcome.NEEDS_PERSON
    assert result.fields["missing"] == which


# --- time zone ---


def test_timezone_is_not_asked_without_publish() -> None:
    prompter = FakePrompter()
    result = step_timezone(prompter, FakeEnvironment(), make_choices(), make_state(), ("comments",))
    assert result is None and prompter.asked == []


def test_timezone_is_asked_once_with_the_detected_default() -> None:
    prompter = FakePrompter(["America/Sao_Paulo"])
    result = step_timezone(prompter, FakeEnvironment(), make_choices(), make_state(), ("publish",))
    assert result is not None and result.step is StepId.TIMEZONE
    assert prompter.asked == ["setup.timezone.question"]
    assert prompter.defaults["setup.timezone.question"] == "Europe/Lisbon"
    assert result.fields == {"timezone": "America/Sao_Paulo"} and result.outcome is Outcome.DONE


def test_timezone_invalid_answers_are_retried_then_skipped() -> None:
    prompter = FakePrompter(["Mars/Base", "nope", "still/no"])
    result = step_timezone(prompter, FakeEnvironment(), make_choices(), make_state(), ("publish",))
    assert result is not None and result.outcome is Outcome.SKIPPED
    assert result.message_key == "setup.timezone.unknown" and "timezone" not in result.fields
    assert prompter.asked.count("setup.timezone.question") == 3


def test_timezone_assume_yes_takes_the_stored_then_the_detected_zone() -> None:
    choices = make_choices(assume_yes=True)
    stored = step_timezone(
        FakePrompter(), FakeEnvironment(), choices, make_state(timezone="Asia/Tokyo"), ("publish",)
    )
    assert stored is not None and stored.fields == {"timezone": "Asia/Tokyo"}
    assert stored.outcome is Outcome.UNCHANGED
    detected = step_timezone(FakePrompter(), FakeEnvironment(), choices, make_state(), ("publish",))
    assert detected is not None and detected.fields == {"timezone": "Europe/Lisbon"}


def test_timezone_assume_yes_without_any_default_is_skipped() -> None:
    env = FakeEnvironment(localtime_target=None)
    result = step_timezone(FakePrompter(), env, make_choices(assume_yes=True), make_state(), ("publish",))
    assert result is not None and result.message_key == "setup.timezone.unknown"
