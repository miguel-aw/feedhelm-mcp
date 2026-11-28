"""Idempotency keys for writes: a repeated key returns the prior outcome and never re-posts.

A write that was started but has no recorded end (crash, timeout, outcome unknown) is never
retried automatically: inside the window it reads as in_flight, past it as unknown. Only
finished keys (done/failed) expire back to "new" after the window.
"""

import sqlite3
from typing import Final, Literal

from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.store import ensure_schema

type IdemState = Literal["new", "in_flight", "done", "failed", "unknown"]
type FinishState = Literal["done", "failed", "unknown"]

IDEMPOTENCY_DDL: Final = """
CREATE TABLE IF NOT EXISTS idempotency_keys (
    key TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    state TEXT NOT NULL,
    result_id TEXT,
    started_at REAL NOT NULL,
    finished_at REAL
);
"""


class IdempotencyStore:
    def __init__(self, db: sqlite3.Connection, clock: WallClock, window_seconds: int) -> None:
        self._db = db
        self._clock = clock
        self._window = window_seconds
        ensure_schema(db, IDEMPOTENCY_DDL)

    def _now(self) -> float:
        return self._clock.now().timestamp()

    def _row(self, key: str) -> tuple[str, str, str, str | None, float, float | None] | None:
        row = self._db.execute(
            "SELECT tool, payload_hash, state, result_id, started_at, finished_at "
            "FROM idempotency_keys WHERE key = ?",
            (key,),
        ).fetchone()
        return None if row is None else tuple(row)

    def _classify(self, row: tuple[str, str, str, str | None, float, float | None]) -> IdemState:
        _, _, state, _, started_at, finished_at = row
        now = self._now()
        if state == "started":
            return "in_flight" if now - started_at <= self._window else "unknown"
        if state == "unknown":
            return "unknown"
        if now - (finished_at if finished_at is not None else started_at) > self._window:
            return "new"
        return "done" if state == "done" else "failed"

    def lookup(self, key: str, tool: str, payload_hash: str) -> tuple[IdemState, str | None, bool]:
        row = self._row(key)
        if row is None:
            return "new", None, False
        state = self._classify(row)
        if state == "new":
            return "new", None, False
        mismatch = row[0] != tool or row[1] != payload_hash
        return state, row[3], mismatch

    def begin(self, key: str, tool: str, payload_hash: str) -> bool:
        """Mark started. True only when this caller owns the attempt (key new or finished-failed)."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            row = self._row(key)
            state = "new" if row is None else self._classify(row)
            if state not in ("new", "failed"):
                self._db.execute("COMMIT")
                return False
            self._db.execute(
                "INSERT OR REPLACE INTO idempotency_keys (key, tool, payload_hash, state, result_id, "
                "started_at, finished_at) VALUES (?, ?, ?, 'started', NULL, ?, NULL)",
                (key, tool, payload_hash, self._now()),
            )
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise
        return True

    def finish(self, key: str, state: FinishState, result_id: str | None) -> None:
        self._db.execute(
            "UPDATE idempotency_keys SET state = ?, result_id = ?, finished_at = ? WHERE key = ?",
            (state, result_id, self._now(), key),
        )
