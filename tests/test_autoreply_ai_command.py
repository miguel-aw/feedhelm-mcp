"""CommandDrafter: the person's own program behind the command port, every failure an ai_error (AUTO-11)."""

import json
from collections.abc import Sequence

import pytest

from feedhelm_mcp.autoreply.ai.command import MAX_OUTPUT_BYTES, CommandDrafter, command_problem
from feedhelm_mcp.autoreply.ai.port import DraftError, DraftRequest
from feedhelm_mcp.setup.core.ports import CommandResult
from tests.fakes.setup_fakes import FakeCommandRunner

PROGRAM = "/opt/tools/draft-reply"
REQUEST = DraftRequest.build("love this photo", "warm and brief", 120)


def drafter(runner: FakeCommandRunner, command: Sequence[str] = (PROGRAM, "--json")) -> CommandDrafter:
    return CommandDrafter(runner, command)


def ok(payload: object) -> FakeCommandRunner:
    return FakeCommandRunner({PROGRAM: CommandResult(0, json.dumps(payload), "")})


async def test_a_valid_run_returns_the_text_and_sends_one_json_object() -> None:
    runner = ok({"text": "Thank you so much!"})
    result = await drafter(runner).draft(REQUEST)
    assert (result.text, result.error) == ("Thank you so much!", None)
    [argv] = runner.calls
    assert argv[:2] == [PROGRAM, "--json"] and len(argv) == 3
    sent = json.loads(argv[2])
    assert sent == {"quoted_comment": "love this photo", "style_note": "warm and brief", "max_chars": 120}


async def test_text_null_means_no_reply() -> None:
    result = await drafter(ok({"text": None})).draft(REQUEST)
    assert (result.text, result.error) == (None, None)


BAD_COMMANDS = [
    (),
    ("",),
    ("draft-reply",),
    ("./draft-reply",),
    ("/opt/../etc/tool",),
    ("/opt/tools/a;b",),
    ("/opt/tools/$(x)",),
    ("/opt/tools/a b|c",),
    ("/opt/tools/x\ny",),
    ("/opt/tools/x", "arg\nnewline"),
    ("/opt/tools/x", "a\x00b"),
]


@pytest.mark.parametrize("command", BAD_COMMANDS)
async def test_a_bad_command_is_refused_before_any_run(command: Sequence[str]) -> None:
    runner = FakeCommandRunner()
    result = await drafter(runner, command).draft(REQUEST)
    assert result.error is DraftError.BAD_COMMAND and result.text is None
    assert runner.calls == []
    assert command_problem(command) is not None


def test_a_good_command_has_no_problem() -> None:
    assert command_problem((PROGRAM, "--json", "--model=small")) is None
    assert command_problem(("/opt/my tools/draft", "-x")) is None


@pytest.mark.parametrize(
    ("result", "error"),
    [
        (CommandResult(1, '{"text": "hi"}', ""), DraftError.FAILED),
        (CommandResult(127, "", "not found"), DraftError.FAILED),
        (CommandResult(124, "", "timeout"), DraftError.TIMEOUT),
        (CommandResult(0, "not json", ""), DraftError.BAD_OUTPUT),
        (CommandResult(0, "[1, 2]", ""), DraftError.BAD_OUTPUT),
        (CommandResult(0, '{"reply": "hi"}', ""), DraftError.BAD_OUTPUT),
        (CommandResult(0, '{"text": 5}', ""), DraftError.BAD_OUTPUT),
        (CommandResult(0, '{"text": "hi"} trailing', ""), DraftError.BAD_OUTPUT),
        (CommandResult(0, '{"text": "' + "x" * MAX_OUTPUT_BYTES + '"}', ""), DraftError.TOO_LARGE),
        (CommandResult(0, "", ""), DraftError.BAD_OUTPUT),
    ],
)
async def test_every_failure_becomes_an_error_result_not_an_exception(
    result: CommandResult, error: DraftError
) -> None:
    runner = FakeCommandRunner({PROGRAM: result})
    got = await drafter(runner).draft(REQUEST)
    assert got.error is error and got.text is None


async def test_a_runner_that_raises_is_contained() -> None:
    class Boom:
        def run(self, argv: Sequence[str]) -> CommandResult:
            raise OSError("boom")

    got = await CommandDrafter(Boom(), (PROGRAM,)).draft(REQUEST)
    assert got.error is DraftError.FAILED


async def test_the_command_is_run_as_an_argument_list_without_a_shell() -> None:
    runner = ok({"text": "Hi"})
    await drafter(runner).draft(REQUEST)
    assert all(isinstance(a, str) for a in runner.calls[0]) and isinstance(runner.calls[0], list)
