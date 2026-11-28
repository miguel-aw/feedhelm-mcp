"""Skill install step: consent, per-file SHA-256 compare, timestamped backup, traversal refusal."""

import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from feedhelm_mcp.setup.adapters.fs import RealFs
from feedhelm_mcp.setup.core.model import Outcome, StepId
from feedhelm_mcp.setup.core.skill_install import install_skill

FILES = {"SKILL.md": b"# skill\n", "references/meta-screens.md": b"screens\n"}


class FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 20, 12, 30, 45, tzinfo=UTC)


def yes() -> bool:
    return True


def no() -> bool:
    return False


def refuse() -> bool:
    raise AssertionError("consent must not be asked")


@pytest.fixture
def skills(tmp_path: Path) -> Path:
    folder = tmp_path / "skills"
    folder.mkdir()
    return folder


def run(skills: Path, files=FILES, ask=yes, dry_run=False):  # type: ignore[no-untyped-def]
    return install_skill(RealFs(FixedClock()), FixedClock(), skills, files, ask, dry_run)


def target(skills: Path) -> Path:
    return skills / "feedhelm-connect"


def test_empty_target_writes_every_file(skills: Path) -> None:
    result = run(skills)
    assert result.step is StepId.INSTALL_SKILL
    assert result.outcome is Outcome.DONE
    assert result.message_key == "setup.skill.done"
    assert (target(skills) / "SKILL.md").read_bytes() == b"# skill\n"
    assert (target(skills) / "references" / "meta-screens.md").read_bytes() == b"screens\n"


def test_declined_writes_nothing(skills: Path) -> None:
    result = run(skills, ask=no)
    assert result.outcome is Outcome.SKIPPED
    assert result.message_key == "setup.skill.declined"
    assert list(skills.iterdir()) == []


def test_identical_is_unchanged_without_asking_or_backup(skills: Path) -> None:
    run(skills)
    result = run(skills, ask=refuse)
    assert result.outcome is Outcome.UNCHANGED
    assert result.message_key == "setup.skill.unchanged"
    assert [p.name for p in skills.iterdir()] == ["feedhelm-connect"]


def test_different_content_is_backed_up_then_updated(skills: Path) -> None:
    run(skills)
    (target(skills) / "SKILL.md").write_bytes(b"edited by hand\n")
    result = run(skills)
    assert result.outcome is Outcome.DONE
    assert result.message_key == "setup.skill.updated"
    assert result.fields["updated"] is True
    backup = skills / "feedhelm-connect.bak-20261120T123045Z"
    assert result.fields["backup"] == backup.name
    assert (backup / "SKILL.md").read_bytes() == b"edited by hand\n"
    assert (backup / "references" / "meta-screens.md").read_bytes() == b"screens\n"
    assert (target(skills) / "SKILL.md").read_bytes() == b"# skill\n"


def test_extra_existing_file_counts_as_different(skills: Path) -> None:
    run(skills)
    (target(skills) / "notes.txt").write_bytes(b"mine")
    result = run(skills)
    assert result.message_key == "setup.skill.updated"
    assert (skills / "feedhelm-connect.bak-20261120T123045Z" / "notes.txt").read_bytes() == b"mine"


@pytest.mark.parametrize(
    "bad", ["../evil.md", "a/../../evil.md", "/abs.md", "a\\b.md", "", "a//b.md", "C:/x.md"]
)
def test_path_traversal_rejected_before_any_write(skills: Path, bad: str) -> None:
    with pytest.raises(ValueError, match="path"):
        run(skills, files={"SKILL.md": b"ok", bad: b"x"})
    assert list(skills.iterdir()) == []
    assert not (skills.parent / "evil.md").exists()


def test_dry_run_writes_nothing_and_does_not_ask(skills: Path) -> None:
    result = run(skills, ask=refuse, dry_run=True)
    assert result.outcome is Outcome.DONE
    assert result.fields["dry_run"] is True
    assert list(skills.iterdir()) == []


def test_files_are_not_executable(skills: Path) -> None:
    run(skills)
    for path in target(skills).rglob("*"):
        if path.is_file():
            assert not stat.S_IMODE(path.stat().st_mode) & 0o111


def test_fs_reports_directories(skills: Path) -> None:
    fs = RealFs(FixedClock())
    assert fs.is_dir(skills) is True
    assert fs.is_dir(skills / "nope") is False
