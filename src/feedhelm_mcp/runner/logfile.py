"""Keep the runner log small and private.

launchd opens the log path itself and never rotates it, so each tick starts by capping it: a log over
the limit is moved to `runner.log.1` (replacing an older copy) and an empty private file takes its
place. Files are 0600 in a 0700 folder; a symlink in the way is refused, never followed.
"""

import os
from pathlib import Path
from typing import Final

_FILE_MODE: Final = 0o600
_DIR_MODE: Final = 0o700
_BACKUP_SUFFIX: Final = ".1"


def _touch_private(path: Path) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, _FILE_MODE)
    os.close(fd)
    os.chmod(path, _FILE_MODE)


def cap_log(path: Path, max_bytes: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, _DIR_MODE)
    if path.is_symlink():
        raise OSError(f"refusing to use a symlink as the runner log: {path.name}")
    if path.exists() and path.stat().st_size > max_bytes:
        backup = path.with_name(path.name + _BACKUP_SUFFIX)
        os.replace(path, backup)
        os.chmod(backup, _FILE_MODE)
    _touch_private(path)
