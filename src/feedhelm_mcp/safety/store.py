"""Thin sqlite3 helper for safety state: WAL, busy timeout, foreign keys, private file."""

import contextlib
import os
import sqlite3
import sys
from pathlib import Path

BUSY_TIMEOUT_MS = 5000
SAFETY_DB_NAME = "safety.db"  # pending approvals, tokens and idempotency keys, inside state_dir()
_PRIVATE_FILE_MODE = 0o600


def open_db(path: Path) -> sqlite3.Connection:
    """Open (creating parents and a 0600 file) a WAL database that waits on locks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32" and not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, _PRIVATE_FILE_MODE))
    db = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
    db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    if sys.platform != "win32":
        for suffix in ("", "-wal", "-shm"):
            with contextlib.suppress(OSError):
                Path(f"{path}{suffix}").chmod(_PRIVATE_FILE_MODE)
    return db


def ensure_schema(db: sqlite3.Connection, ddl: str) -> None:
    """Run idempotent DDL (CREATE ... IF NOT EXISTS statements)."""
    db.executescript(ddl)
