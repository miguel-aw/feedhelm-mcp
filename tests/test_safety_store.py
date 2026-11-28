"""sqlite helper: WAL, busy timeout, foreign keys, 0600 file, idempotent schema."""

import stat
import sys
from pathlib import Path

import pytest

from feedhelm_mcp.safety.store import ensure_schema, open_db

DDL = "CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY, v TEXT)"


def test_open_db_sets_pragmas_and_creates_parents(tmp_path: Path) -> None:
    db = open_db(tmp_path / "a" / "b" / "state.db")
    try:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        db.close()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_db_file_is_0600(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    open_db(path).close()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_ensure_schema_is_idempotent(tmp_path: Path) -> None:
    db = open_db(tmp_path / "state.db")
    try:
        ensure_schema(db, DDL)
        db.execute("INSERT INTO t (v) VALUES ('x')")
        ensure_schema(db, DDL)
        assert db.execute("SELECT count(*) FROM t").fetchone()[0] == 1
    finally:
        db.close()
