"""Reusable fakes for the guided-setup ports: scripted prompts, recorded commands, fixed environment."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from feedhelm_mcp.setup.core.model import SetupChoices
from feedhelm_mcp.setup.core.ports import CommandResult
from feedhelm_mcp.setup.core.state import SetupState


class FakePrompter:
    """Replays scripted answers in order and records every question key it was asked."""

    def __init__(self, answers: Sequence[object] = ()) -> None:
        self._answers = list(answers)
        self.asked: list[str] = []
        self.said: list[str] = []
        self.defaults: dict[str, object] = {}
        self.language: str | None = None

    def _next(self, key: str) -> object:
        self.asked.append(key)
        if not self._answers:
            raise AssertionError(f"no scripted answer left for {key!r}")
        return self._answers.pop(0)

    def ask_choice(self, question_key: str, options: Sequence[str], default: str) -> str:
        answer = self._next(question_key)
        self.defaults[question_key] = default
        assert isinstance(answer, str)
        assert answer in options, f"{answer!r} not in {list(options)!r}"
        return answer

    def ask_yes_no(self, question_key: str, default: bool) -> bool:
        answer = self._next(question_key)
        assert isinstance(answer, bool)
        return answer

    def ask_text(self, question_key: str, pattern: str, default: str) -> str:
        answer = self._next(question_key)
        self.defaults[question_key] = default
        assert isinstance(answer, str)
        return answer

    def ask_choice_bilingual(self, question_key: str, options: Sequence[str], default: str) -> str:
        return self.ask_choice(question_key, options, default)

    def set_language(self, language: str) -> None:
        self.language = language

    def say(self, message_key: str, **fields: object) -> None:
        self.said.append(message_key)

    def wait_enter(self, prompt_key: str) -> None:
        self.asked.append(prompt_key)


class FakeCommandRunner:
    """Records argv lists; returns scripted results keyed by argv[0] or a default success."""

    def __init__(self, results: Mapping[str, CommandResult] | None = None) -> None:
        self.calls: list[list[str]] = []
        self._results = dict(results or {})

    def run(self, argv: Sequence[str]) -> CommandResult:
        assert not isinstance(argv, str), "argv must be a list, never a shell string"
        self.calls.append(list(argv))
        return self._results.get(argv[0], CommandResult(0, "", ""))


@dataclass(frozen=True)
class FakeEnvironment:
    platform: str = "darwin"
    home: Path = Path("/fake-home")
    which_table: Mapping[str, str] = field(default_factory=dict)
    is_tty: bool = True
    executable: str = "/abs/venv/bin/python"
    uid: int | None = 501
    localtime_target: str | None = "/var/db/timezone/zoneinfo/Europe/Lisbon"

    def which(self, name: str) -> str | None:
        return self.which_table.get(name)


def which_from(table: Mapping[str, str]) -> Callable[[str], str | None]:
    return table.get


class FakeFs:
    """In-memory Fs: files by path, directories implied by file paths, every write recorded."""

    def __init__(self, files: Mapping[Path, bytes] | None = None) -> None:
        self.files: dict[Path, bytes] = dict(files or {})
        self.dirs: set[Path] = set()
        self.writes: list[Path] = []
        self.backups: list[Path] = []

    def exists(self, path: Path) -> bool:
        return path in self.files or self.is_dir(path)

    def is_dir(self, path: Path) -> bool:
        return path in self.dirs or any(path in other.parents for other in self.files)

    def read_bytes(self, path: Path) -> bytes:
        return self.files[path]

    def write_atomic(self, path: Path, data: bytes, backup: bool) -> Path | None:
        made: Path | None = None
        if backup and path in self.files:
            made = path.with_name(f"{path.name}.bak-{len(self.backups) + 1}")
            self.files[made] = self.files[path]
            self.backups.append(made)
        self.files[path] = data
        self.writes.append(path)
        return made

    def list_dir(self, path: Path) -> list[str]:
        names = {other.relative_to(path).parts[0] for other in self.files if path in other.parents} | {
            d.relative_to(path).parts[0] for d in self.dirs if path in d.parents
        }
        return sorted(names)

    def mode_of(self, path: Path) -> int | None:
        return 0o600 if path in self.files else None

    def remove(self, path: Path) -> bool:
        return self.files.pop(path, None) is not None

    def remove_tree(self, path: Path, *, inside: Path) -> bool:
        assert inside in path.parents, "remove_tree must stay inside its root"
        doomed = [other for other in self.files if path in other.parents]
        for other in doomed:
            del self.files[other]
        known = path in self.dirs
        self.dirs = {d for d in self.dirs if d != path and path not in d.parents}
        return bool(doomed) or known


class FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 20, 12, 0, 0, tzinfo=UTC)


def make_choices(**overrides: object) -> SetupChoices:
    values: dict[str, object] = {
        "language": "auto",
        "approval_mode": "auto",
        "write_capabilities": (),
        "app_id": None,
        "ig_user_id": None,
        "assume_yes": False,
        "dry_run": False,
    }
    values.update(overrides)
    return SetupChoices(**values)  # type: ignore[arg-type]


def make_state(**overrides: object) -> SetupState:
    values: dict[str, object] = {"config_path": Path("/fake-home/.config/feedhelm/config.toml")}
    values.update(overrides)
    return SetupState(**values)  # type: ignore[arg-type]
