"""Claude Desktop registration step over the real atomic Fs inside tmp_path."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from feedhelm_mcp.setup.adapters.fs import RealFs
from feedhelm_mcp.setup.core.desktop_install import register_desktop
from feedhelm_mcp.setup.core.model import Outcome, RegistrationDeps, StepId
from tests.fakes.setup_fakes import FakeCommandRunner, FakeEnvironment

ENTRY = {"command": "/abs/venv/bin/python", "args": ["-m", "feedhelm_mcp", "serve"]}
CANARY = "CANARY-SECRET-9f3a"


class StepClock:
    def __init__(self) -> None:
        self.tick = 0

    def now(self) -> datetime:
        self.tick += 1
        return datetime(2026, 11, 20, 12, 0, self.tick, tzinfo=UTC)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    folder = tmp_path / "work-home"
    folder.mkdir()
    return folder


def app_dir(home: Path) -> Path:
    return home / "Library" / "Application Support" / "Claude"


def make_deps(home: Path, *, dry_run: bool = False) -> RegistrationDeps:
    clock = StepClock()
    return RegistrationDeps(
        fs=RealFs(clock),
        runner=FakeCommandRunner(),
        env=FakeEnvironment(platform="darwin", home=home),
        clock=clock,
        redact=lambda s: s,
        dry_run=dry_run,
    )


def yes() -> bool:
    return True


def no() -> bool:
    return False


def refuse() -> bool:
    raise AssertionError("consent must not be asked")


def config(home: Path) -> Path:
    return app_dir(home) / "claude_desktop_config.json"


def backups(home: Path) -> list[str]:
    return sorted(p.name for p in app_dir(home).iterdir() if ".bak-" in p.name)


def test_app_dir_missing_is_skipped_and_nothing_created(home: Path) -> None:
    result = register_desktop(make_deps(home), ENTRY, refuse, refuse)
    assert result.step is StepId.REGISTER_DESKTOP
    assert result.outcome is Outcome.SKIPPED
    assert result.message_key == "setup.register.desktop.skipped_no_app"
    assert list(home.iterdir()) == []


def test_config_missing_is_created_without_backup(home: Path) -> None:
    app_dir(home).mkdir(parents=True)
    result = register_desktop(make_deps(home), ENTRY, refuse, yes)
    assert result.outcome is Outcome.DONE
    assert result.message_key == "setup.register.desktop.done"
    assert result.fields["hint_key"] == "setup.register.desktop.restart_hint"
    assert json.loads(config(home).read_text())["mcpServers"]["feedhelm"] == ENTRY
    assert backups(home) == []


def test_merge_keeps_other_servers_backs_up_and_second_run_is_unchanged(home: Path) -> None:
    app_dir(home).mkdir(parents=True)
    other = {"mcpServers": {"other": {"command": "/x"}}, "theme": "dark"}
    config(home).write_text(json.dumps(other))
    deps = make_deps(home)
    first = register_desktop(deps, ENTRY, refuse, yes)
    assert first.outcome is Outcome.DONE
    merged = json.loads(config(home).read_text())
    assert merged["mcpServers"]["other"] == {"command": "/x"}
    assert merged["theme"] == "dark"
    assert len(backups(home)) == 1
    second = register_desktop(deps, ENTRY, refuse, refuse)
    assert second.outcome is Outcome.UNCHANGED
    assert second.message_key == "setup.register.desktop.unchanged"
    assert len(backups(home)) == 1


def test_invalid_json_is_untouched_and_needs_person(home: Path) -> None:
    app_dir(home).mkdir(parents=True)
    config(home).write_bytes(b"{ not json")
    result = register_desktop(make_deps(home), ENTRY, refuse, yes)
    assert result.outcome is Outcome.NEEDS_PERSON
    assert result.message_key == "setup.register.desktop.invalid_file"
    assert str(config(home)) == result.fields["path"]
    assert config(home).read_bytes() == b"{ not json"
    assert backups(home) == []


def test_bad_shape_is_untouched_and_needs_person(home: Path) -> None:
    app_dir(home).mkdir(parents=True)
    raw = json.dumps({"mcpServers": []}).encode()
    config(home).write_bytes(raw)
    result = register_desktop(make_deps(home), ENTRY, refuse, yes)
    assert result.outcome is Outcome.NEEDS_PERSON
    assert result.message_key == "setup.register.desktop.bad_shape"
    assert config(home).read_bytes() == raw


def test_different_entry_consent_no_is_skipped_byte_identical(home: Path) -> None:
    app_dir(home).mkdir(parents=True)
    raw = json.dumps({"mcpServers": {"feedhelm": {"command": "/old"}}}).encode()
    config(home).write_bytes(raw)
    result = register_desktop(make_deps(home), ENTRY, no, yes)
    assert result.outcome is Outcome.SKIPPED
    assert config(home).read_bytes() == raw
    assert backups(home) == []


def test_different_entry_consent_yes_replaces_with_backup(home: Path) -> None:
    app_dir(home).mkdir(parents=True)
    config(home).write_text(json.dumps({"mcpServers": {"feedhelm": {"command": "/old"}}}))
    result = register_desktop(make_deps(home), ENTRY, yes, refuse)
    assert result.outcome is Outcome.DONE
    assert json.loads(config(home).read_text())["mcpServers"]["feedhelm"] == ENTRY
    assert len(backups(home)) == 1


def test_proceed_declined_writes_nothing(home: Path) -> None:
    app_dir(home).mkdir(parents=True)
    result = register_desktop(make_deps(home), ENTRY, refuse, no)
    assert result.outcome is Outcome.SKIPPED
    assert not config(home).exists()


def test_dry_run_writes_nothing(home: Path) -> None:
    app_dir(home).mkdir(parents=True)
    result = register_desktop(make_deps(home, dry_run=True), ENTRY, refuse, yes)
    assert result.outcome is Outcome.DONE
    assert result.fields["dry_run"] is True
    assert not config(home).exists()


def test_canary_never_written(home: Path) -> None:
    app_dir(home).mkdir(parents=True)
    register_desktop(make_deps(home), ENTRY, refuse, yes)
    assert CANARY not in config(home).read_text()
