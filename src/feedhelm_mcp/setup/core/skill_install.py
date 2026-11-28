"""Install the packaged skill into the Claude Code skills directory, only after consent.

Files arrive as a mapping of relative posix path to bytes (read from package data by the
shell). Comparison is per-file SHA-256; a differing install is first copied to a
timestamped backup directory. Nothing is ever deleted (the port has no delete).
"""

import hashlib
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from typing import Final

from feedhelm_mcp.setup.core.model import Outcome, StepId, StepResult
from feedhelm_mcp.setup.core.ports import Clock, Fs

SKILL_DIR: Final = "feedhelm-connect"
STEP: Final = StepId.INSTALL_SKILL


def _check_relative(rel: str) -> None:
    parts = rel.split("/")
    if (
        not rel
        or "\\" in rel
        or ":" in rel
        or rel.startswith("/")
        or any(p in ("", ".", "..") for p in parts)
    ):
        raise ValueError(f"unsafe skill file path: {rel!r}")
    if PurePosixPath(rel).is_absolute():
        raise ValueError(f"unsafe skill file path: {rel!r}")


def _walk(fs: Fs, root: Path, prefix: str = "") -> dict[str, Path]:
    found: dict[str, Path] = {}
    if not fs.is_dir(root):
        return found
    for name in fs.list_dir(root):
        child = root / name
        rel = f"{prefix}{name}"
        if fs.is_dir(child):
            found.update(_walk(fs, child, f"{rel}/"))
        else:
            found[rel] = child
    return found


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def install_skill(
    fs: Fs,
    clock: Clock,
    skills_dir: Path,
    files: Mapping[str, bytes],
    ask_proceed: Callable[[], bool],
    dry_run: bool,
) -> StepResult:
    for rel in files:
        _check_relative(rel)
    target = skills_dir / SKILL_DIR
    existing = _walk(fs, target)
    if existing and set(existing) == set(files):
        if all(_digest(fs.read_bytes(existing[r])) == _digest(files[r]) for r in files):
            return StepResult(STEP, Outcome.UNCHANGED, "setup.skill.unchanged")
    if dry_run:
        return StepResult(STEP, Outcome.DONE, "setup.skill.done", {"dry_run": True})
    if not ask_proceed():
        return StepResult(STEP, Outcome.SKIPPED, "setup.skill.declined")
    backup_name: str | None = None
    if existing:
        stamp = clock.now().strftime("%Y%m%dT%H%M%SZ")
        backup_name = f"{SKILL_DIR}.bak-{stamp}"
        for rel, path in existing.items():
            fs.write_atomic(skills_dir / backup_name / rel, fs.read_bytes(path), backup=False)
    for rel, data in files.items():
        fs.write_atomic(target / rel, data, backup=False)
    if backup_name is None:
        return StepResult(STEP, Outcome.DONE, "setup.skill.done")
    return StepResult(STEP, Outcome.DONE, "setup.skill.updated", {"updated": True, "backup": backup_name})
