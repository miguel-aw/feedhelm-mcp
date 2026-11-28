"""Filesystem adapter: atomic replace, timestamped private backups, mode preservation.

Client configs can hold other servers' environment values, so new files and every backup
are created private (0o600); an existing file keeps its own mode. A symlinked target or
parent directory is refused so a write can never be redirected elsewhere.
"""

import contextlib
import os
import shutil
import stat
import tempfile
from pathlib import Path

from feedhelm_mcp.setup.core.ports import Clock

PRIVATE_MODE = 0o600


class UnsafePath(OSError):
    """The target or its parent directory is a symbolic link."""


class RealFs:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def exists(self, path: Path) -> bool:
        return path.exists()

    def is_dir(self, path: Path) -> bool:
        return path.is_dir()

    def read_bytes(self, path: Path) -> bytes:
        return path.read_bytes()

    def list_dir(self, path: Path) -> list[str]:
        return sorted(os.listdir(path))

    def mode_of(self, path: Path) -> int | None:
        try:
            return stat.S_IMODE(path.stat().st_mode)
        except FileNotFoundError:
            return None

    def _make_backup(self, path: Path) -> Path:
        stamp = self._clock.now().strftime("%Y%m%dT%H%M%SZ")
        backup = path.with_name(f"{path.name}.bak-{stamp}")
        shutil.copyfile(path, backup)
        backup.chmod(PRIVATE_MODE)
        return backup

    def write_atomic(self, path: Path, data: bytes, backup: bool) -> Path | None:
        if path.is_symlink() or path.parent.is_symlink():
            raise UnsafePath("refusing to write through a symbolic link")
        existing_mode = self.mode_of(path)
        made = self._make_backup(path) if backup and existing_mode is not None else None
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp_name, PRIVATE_MODE if existing_mode is None else existing_mode)
            os.replace(tmp_name, path)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp_name)
            raise
        return made

    def remove(self, path: Path) -> bool:
        if path.is_symlink():
            raise UnsafePath("refusing to remove a symbolic link")
        if not path.exists():
            return False
        if not path.is_file():
            raise UnsafePath("refusing to remove something that is not a regular file")
        path.unlink()
        return True

    def remove_tree(self, path: Path, *, inside: Path) -> bool:
        if path.is_symlink():
            raise UnsafePath("refusing to remove a symbolic link")
        root = inside.resolve()
        target = path.resolve()
        if target == root or root not in target.parents:
            raise UnsafePath("refusing to remove a folder outside the allowed root")
        if not target.exists():
            return False
        if not target.is_dir():
            raise UnsafePath("refusing to remove something that is not a folder")
        shutil.rmtree(target)
        return True
