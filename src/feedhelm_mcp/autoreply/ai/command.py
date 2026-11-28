"""CommandDrafter: the person's own program, run through the same command port setup uses.

The model call lives in a program the person configures (`autoreply_ai_command`); this package never
imports or names a model SDK. The program gets one JSON object as its last argument (the port closes
stdin) and answers one JSON object on stdout: `{"text": "..."}` or `{"text": null}`. The command must
be an absolute path with no shell metacharacters and runs as an argument list, never through a shell.
Every failure (bad command, exit code, timeout, bad or oversize output) is an `ai_error` result.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import PurePosixPath, PureWindowsPath
from typing import Final

import anyio

from feedhelm_mcp.autoreply.ai.port import DraftError, DraftRequest, DraftResult
from feedhelm_mcp.setup.core.ports import CommandResult, CommandRunner

MAX_OUTPUT_BYTES: Final = 4096
TIMEOUT_CODE: Final = 124
_SAFE_PATH: Final = re.compile(r"[A-Za-z0-9_./ +@:\\-]+")


def _is_absolute(path: str) -> bool:
    return PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute()


def command_problem(command: Sequence[str]) -> str | None:
    """A short code for why the command is not allowed, or None. Never echoes the command."""
    if not command or not command[0]:
        return "empty"
    program = command[0]
    if not _is_absolute(program):
        return "not_absolute"
    if not _SAFE_PATH.fullmatch(program) or ".." in re.split(r"[\\/]", program):
        return "unsafe_path"
    if any(ord(ch) < 32 or ord(ch) == 127 for arg in command for ch in arg):
        return "control_character"
    return None


def _parse(result: CommandResult) -> DraftResult:
    if result.returncode == TIMEOUT_CODE:
        return DraftResult(error=DraftError.TIMEOUT)
    if result.returncode != 0:
        return DraftResult(error=DraftError.FAILED)
    if len(result.stdout.encode("utf-8")) > MAX_OUTPUT_BYTES:
        return DraftResult(error=DraftError.TOO_LARGE)
    try:
        body = json.loads(result.stdout)
    except ValueError:
        return DraftResult(error=DraftError.BAD_OUTPUT)
    if not isinstance(body, dict) or set(body) != {"text"}:
        return DraftResult(error=DraftError.BAD_OUTPUT)
    text = body["text"]
    if text is None or isinstance(text, str):
        return DraftResult(text=text)
    return DraftResult(error=DraftError.BAD_OUTPUT)


class CommandDrafter:
    def __init__(self, runner: CommandRunner, command: Sequence[str]) -> None:
        self._runner = runner
        self._command = tuple(command)

    async def draft(self, request: DraftRequest) -> DraftResult:
        if command_problem(self._command) is not None:
            return DraftResult(error=DraftError.BAD_COMMAND)
        argv = [*self._command, json.dumps(asdict(request), ensure_ascii=True, separators=(",", ":"))]
        try:
            result = await anyio.to_thread.run_sync(self._runner.run, argv)
        except Exception:
            return DraftResult(error=DraftError.FAILED)
        return _parse(result)
