"""The kill switch: one stat-based check that fails closed.

Auto replies are paused when ANY of these hold: the consent row is missing, the database flag is
set, the PAUSED flag file exists (a symlink counts), or the runner is halted by an account lock.
The check runs a stat on every call (no caching) so a flag created a moment ago is seen at once.
Pausing never deletes inbox rows.
"""

import contextlib
import os
from enum import StrEnum
from pathlib import Path
from typing import Final

from feedhelm_mcp.autoreply.paths import autoreply_dir, paused_flag_path
from feedhelm_mcp.autoreply.store import AutoreplyStore

KEY_ENABLED_AT: Final = "enabled_at"
KEY_PAUSED: Final = "paused"
_FLAG_MODE: Final = 0o600


class ResumeOutcome(StrEnum):
    RESUMED = "resumed"
    STILL_HALTED = "still_halted"


def _flag_present(state_dir: Path) -> bool:
    try:
        os.lstat(paused_flag_path(state_dir))
    except FileNotFoundError:
        # A missing folder is fine only when it is really absent; an unreadable one is not.
        try:
            os.lstat(autoreply_dir(state_dir))
        except FileNotFoundError:
            return False
        except OSError:
            return True
        return False
    except OSError:
        return True
    return True


def paused(state_dir: Path, store: AutoreplyStore | None, *, runner_halted: bool) -> bool:
    if runner_halted or store is None or _flag_present(state_dir):
        return True
    if store.kv_get(KEY_ENABLED_AT) is None:
        return True
    return store.kv_get(KEY_PAUSED) is not None


def pause(state_dir: Path, store: AutoreplyStore) -> None:
    flag = paused_flag_path(state_dir)
    if not flag.is_symlink():
        fd = os.open(flag, os.O_CREAT | os.O_WRONLY, _FLAG_MODE)
        os.close(fd)
    store.kv_set(KEY_PAUSED, "1")


def resume(state_dir: Path, store: AutoreplyStore, *, runner_halted: bool) -> ResumeOutcome:
    if runner_halted:
        return ResumeOutcome.STILL_HALTED
    with contextlib.suppress(FileNotFoundError):
        paused_flag_path(state_dir).unlink()
    store.kv_delete(KEY_PAUSED)
    return ResumeOutcome.RESUMED
