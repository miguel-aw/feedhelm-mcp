"""Ports the setup flow depends on. Real implementations live in setup/adapters; fakes in tests.

Prompts take message KEYS (never prose) so the shell decides the language.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


class Prompter(Protocol):
    def ask_choice(self, question_key: str, options: Sequence[str], default: str) -> str: ...

    def ask_yes_no(self, question_key: str, default: bool) -> bool: ...

    def ask_text(self, question_key: str, pattern: str, default: str) -> str: ...

    def ask_choice_bilingual(self, question_key: str, options: Sequence[str], default: str) -> str:
        """Like ask_choice, but the question is shown in both languages (before one is chosen)."""
        ...

    def set_language(self, language: str) -> None:
        """Use this language ("en" or "pt-BR") for every prompt that follows."""
        ...

    def say(self, message_key: str, **fields: object) -> None:
        """Show a plain message (key plus small str/int fields) without asking anything."""
        ...

    def wait_enter(self, prompt_key: str) -> None: ...


class Fs(Protocol):
    def exists(self, path: Path) -> bool: ...

    def is_dir(self, path: Path) -> bool: ...

    def read_bytes(self, path: Path) -> bytes: ...

    def write_atomic(self, path: Path, data: bytes, backup: bool) -> Path | None:
        """Replace `path` atomically; return the backup path when one was made."""
        ...

    def list_dir(self, path: Path) -> list[str]: ...

    def mode_of(self, path: Path) -> int | None: ...

    def remove(self, path: Path) -> bool:
        """Delete one regular file. False when it is absent; a symlink or folder is refused."""
        ...

    def remove_tree(self, path: Path, *, inside: Path) -> bool:
        """Delete a folder tree that lives strictly inside `inside`. False when it is absent."""
        ...


class CommandRunner(Protocol):
    def run(self, argv: Sequence[str]) -> CommandResult:
        """Run an argument list. A shell is never used."""
        ...


class Environment(Protocol):
    @property
    def platform(self) -> str: ...

    @property
    def home(self) -> Path: ...

    @property
    def is_tty(self) -> bool: ...

    @property
    def executable(self) -> str: ...

    @property
    def uid(self) -> int | None:
        """The numeric user id (None where there is none, such as Windows)."""
        ...

    @property
    def localtime_target(self) -> str | None:
        """Where the system time zone link points (for example .../zoneinfo/Europe/Lisbon), if known."""
        ...

    def which(self, name: str) -> str | None: ...


class Clock(Protocol):
    def now(self) -> datetime: ...
