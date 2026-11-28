"""The ONLY place setup starts a child process.

Argument lists only, a shell is never used, stdin is closed, and every call has a timeout.
Timeouts and missing programs become results (124 / 127) instead of exceptions so the
flow can explain them in plain words. Only the program name is ever logged.
"""

import logging
import subprocess
from collections.abc import Sequence
from typing import Final

from feedhelm_mcp.setup.core.ports import CommandResult

DEFAULT_TIMEOUT_SECONDS: Final = 60.0
TIMEOUT_CODE: Final = 124
NOT_FOUND_CODE: Final = 127

log = logging.getLogger(__name__)


class SubprocessRunner:
    def __init__(self, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._timeout = timeout_seconds

    def run(self, argv: Sequence[str]) -> CommandResult:
        if isinstance(argv, str):
            raise TypeError("argv must be a list of arguments, never a shell string")
        args = list(argv)
        log.debug("running program %s", args[0] if args else "")
        try:
            done = subprocess.run(  # noqa: S603  (argument list, no shell, program chosen by setup)
                args,
                capture_output=True,
                text=True,
                check=False,
                timeout=self._timeout,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            return CommandResult(TIMEOUT_CODE, "", "timeout")
        except OSError:
            return CommandResult(NOT_FOUND_CODE, "", "not found")
        return CommandResult(done.returncode, done.stdout, done.stderr)
