"""Hidden prompt for secrets. Reads only from a real terminal with echo off.

getpass falls back to echoing when it cannot open the terminal; that fallback warns first,
so the warning is turned into an error and the command refuses instead.
"""

import getpass
import sys
import warnings
from collections.abc import Callable
from typing import Final, Literal

from feedhelm_mcp.redact.redactor import MIN_SECRET_LENGTH

MIN_SECRET_INPUT_LENGTH: Final = MIN_SECRET_LENGTH
QUOTES: Final = ("'", '"')

type InvalidReason = Literal["empty", "whitespace", "too_short"]


class PromptUnavailable(Exception):
    """No real terminal, or echo could not be turned off."""

    def __init__(self) -> None:
        super().__init__("no terminal available for a hidden prompt")


class PromptCancelled(Exception):
    def __init__(self) -> None:
        super().__init__("input cancelled")


class InvalidSecretInput(ValueError):
    def __init__(self, reason: InvalidReason) -> None:
        self.reason: InvalidReason = reason
        super().__init__(f"invalid secret input: {reason}")


def hidden_prompt(
    label: str,
    *,
    stdin_isatty: Callable[[], bool] | None = None,
    read: Callable[[str], str] | None = None,
) -> str:
    """Ask for a value without echo. Raises PromptUnavailable or PromptCancelled."""
    is_tty = stdin_isatty if stdin_isatty is not None else sys.stdin.isatty
    reader = read if read is not None else getpass.getpass
    if not is_tty():
        raise PromptUnavailable
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return reader(label)
        except getpass.GetPassWarning:
            raise PromptUnavailable from None
        except (EOFError, KeyboardInterrupt):
            raise PromptCancelled from None


def clean_secret_input(raw: str, *, min_length: int | None = None) -> str:
    """Trim spaces, strip one pair of surrounding quotes, then validate. Never echoes the input."""
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in QUOTES:
        value = value[1:-1]
    if not value:
        raise InvalidSecretInput("empty")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise InvalidSecretInput("whitespace")
    if len(value) < (MIN_SECRET_INPUT_LENGTH if min_length is None else min_length):
        raise InvalidSecretInput("too_short")
    return value
