"""A named lock shared by processes: non-blocking flock on a private file.

The kernel drops the lock when the holder exits or crashes, so nothing can stay stuck. The file is
opened with O_NOFOLLOW (a planted symlink is refused, never followed) and created 0600 inside a
0700 directory. Two opens in one process are separate open file descriptions, so they conflict, which
makes the helper testable in one process. On win32 there is no runner, so the handle is a no-op.
"""

import contextlib
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import TracebackType
from typing import Final

POLL_SECONDS: Final = 0.2
"""How often a waiting process checks again; short enough to feel instant, long enough to stay idle."""
_PRIVATE_FILE_MODE: Final = 0o600
_PRIVATE_DIR_MODE: Final = 0o700


class LockHandle:
    def __init__(self, fd: int | None) -> None:
        self._fd = fd

    def release(self) -> None:
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        with contextlib.suppress(OSError):
            os.close(fd)  # closing the descriptor drops the flock

    def __enter__(self) -> "LockHandle":
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.release()


def try_lock(path: Path, *, platform: str = sys.platform) -> LockHandle | None:
    """The lock handle when free, None when another holder has it. Raises OSError for a symlink."""
    if platform == "win32":
        return LockHandle(None)
    import fcntl

    path.parent.mkdir(mode=_PRIVATE_DIR_MODE, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, _PRIVATE_FILE_MODE)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return LockHandle(fd)


async def wait_lock(
    path: Path,
    wait_seconds: float,
    sleep: Callable[[float], Awaitable[None]],
    monotonic: Callable[[], float],
    *,
    platform: str = sys.platform,
) -> LockHandle | None:
    """Poll for the lock until the deadline; `wait_seconds` 0 means exactly one try."""
    deadline = monotonic() + wait_seconds
    while True:
        handle = try_lock(path, platform=platform)
        if handle is not None:
            return handle
        remaining = deadline - monotonic()
        if remaining <= 0:
            return None
        await sleep(min(POLL_SECONDS, remaining))
