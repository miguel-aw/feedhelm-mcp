"""Private spool for scheduled local videos.

A LaunchAgent-started runner may not be allowed into the person's Desktop or Downloads, and the
person may move or edit the file after approving the post. So scheduling copies the video here,
under a name built only from the schedule id and the extension, and checks the copy's sha256
against the hash taken at intake. Synchronous on purpose: callers run it in a worker thread.
"""

import hashlib
import os
import re
import shutil
from pathlib import Path
from typing import Final

from feedhelm_mcp.scheduling.model import SCHEDULE_ID_PATTERN

KEY_FULL: Final = "sched.spool_full"
KEY_CHANGED: Final = "sched.spool_copy_changed"
KEY_BAD_NAME: Final = "sched.spool_bad_name"

_DIR_MODE: Final = 0o700
_FILE_MODE: Final = 0o600
_CHUNK: Final = 1024 * 1024
_EXT = re.compile(r"^\.[a-z0-9]{1,8}$")
_NAME = re.compile(r"^[0-9a-f]{32}\.[a-z0-9]{1,8}$")
_ID = re.compile(SCHEDULE_ID_PATTERN)


class SpoolError(Exception):
    """A spool problem, carried as a catalog key (no text in this layer)."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


class SpoolCopy:
    __slots__ = ("name", "size")

    def __init__(self, name: str, size: int) -> None:
        self.name = name
        self.size = size


def spool_dir(state_dir: Path) -> Path:
    folder = state_dir / "runner" / "spool"
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(state_dir / "runner", _DIR_MODE)
    os.chmod(folder, _DIR_MODE)
    return folder


def spool_bytes(state_dir: Path) -> int:
    folder = spool_dir(state_dir)
    total = 0
    for entry in folder.iterdir():
        info = entry.lstat()
        if entry.is_symlink() or not entry.is_file():
            continue
        total += info.st_size
    return total


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def copy_into_spool(
    state_dir: Path,
    source: Path,
    schedule_id: str,
    ext: str,
    expected_sha256: str,
    max_total_bytes: int,
) -> SpoolCopy:
    if not _ID.fullmatch(schedule_id) or not _EXT.fullmatch(ext):
        raise SpoolError(KEY_BAD_NAME)
    folder = spool_dir(state_dir)
    size = source.stat().st_size
    if spool_bytes(state_dir) + size > max_total_bytes:
        raise SpoolError(KEY_FULL)
    name = f"{schedule_id}{ext}"
    target = folder / name
    if target.is_symlink():
        raise SpoolError(KEY_BAD_NAME)
    partial = folder / f".{name}.part"
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
        fd = os.open(partial, flags, _FILE_MODE)
        with os.fdopen(fd, "wb") as out, open(source, "rb") as src:
            shutil.copyfileobj(src, out, _CHUNK)
        os.chmod(partial, _FILE_MODE)
        if _hash(partial) != expected_sha256:
            raise SpoolError(KEY_CHANGED)
        os.replace(partial, target)
    except OSError as exc:
        raise SpoolError(KEY_BAD_NAME) from exc
    finally:
        partial.unlink(missing_ok=True)
    return SpoolCopy(name, size)


def delete_spool(state_dir: Path, name: str) -> bool:
    if not _NAME.fullmatch(name):
        raise SpoolError(KEY_BAD_NAME)
    target = spool_dir(state_dir) / name
    try:
        target.unlink()
    except FileNotFoundError:
        return False
    return True
