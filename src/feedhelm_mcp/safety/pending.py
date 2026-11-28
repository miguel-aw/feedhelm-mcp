"""Pending approvals: what the person is asked to approve in `confirm` mode.

The pending id (8 hex chars) is shown to the model and is NOT a credential; only a token
issued from it by the person-run command authorizes anything. The stored payload is the
FULL scrubbed payload, so the person reviews everything; only a hard size ceiling can cut it,
and then `truncated` is set and approval is refused.
"""

import json
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.payload import scrub_payload_full
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.store import ensure_schema

MAX_PAYLOAD_BYTES: Final = 64 * 1024
PENDING_DDL: Final = """
CREATE TABLE IF NOT EXISTS pending_approvals (
    id TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    truncated INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    issued_at REAL
);
CREATE INDEX IF NOT EXISTS pending_open ON pending_approvals (tool, payload_hash);
"""
_COLUMNS: Final = "id, tool, payload_hash, payload_json, truncated, created_at, expires_at, issued_at"
_ID_RETRIES: Final = 8


@dataclass(frozen=True)
class PendingApproval:
    id: str
    tool: str
    payload_hash: str
    payload: dict[str, Any]
    truncated: bool
    created_at: datetime
    expires_at: datetime
    issued: bool = False


def _from_row(row: tuple[Any, ...]) -> PendingApproval:
    return PendingApproval(
        id=row[0],
        tool=row[1],
        payload_hash=row[2],
        payload=json.loads(row[3]),
        truncated=bool(row[4]),
        created_at=datetime.fromtimestamp(row[5], UTC),
        expires_at=datetime.fromtimestamp(row[6], UTC),
        issued=row[7] is not None,
    )


class PendingStore:
    def __init__(
        self,
        db: sqlite3.Connection,
        clock: WallClock,
        ttl_seconds: int,
        *,
        redactor: Redactor | None = None,
        max_open_per_tool: int = 5,
        max_open_total: int = 20,
    ) -> None:
        self._db = db
        self._clock = clock
        self._ttl = ttl_seconds
        self._redactor = redactor or Redactor()
        self._per_tool = max_open_per_tool
        self._total = max_open_total
        ensure_schema(db, PENDING_DDL)

    def _now(self) -> float:
        return self._clock.now().timestamp()

    def _scrubbed(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        full = scrub_payload_full(payload, self._redactor)
        blob = json.dumps(full, ensure_ascii=False)
        if len(blob.encode("utf-8")) <= MAX_PAYLOAD_BYTES:
            return full, False
        return {"preview": blob[:MAX_PAYLOAD_BYTES]}, True

    def _open_count(self, now: float, tool: str | None = None) -> int:
        sql = "SELECT count(*) FROM pending_approvals WHERE expires_at > ? AND issued_at IS NULL"
        params: tuple[Any, ...] = (now,)
        if tool is not None:
            sql += " AND tool = ?"
            params += (tool,)
        return int(self._db.execute(sql, params).fetchone()[0])

    def record(self, tool: str, payload_hash: str, payload: dict[str, Any]) -> PendingApproval:
        now = self._now()
        self._db.execute("BEGIN IMMEDIATE")
        try:
            existing = self._db.execute(
                f"SELECT {_COLUMNS} FROM pending_approvals "  # noqa: S608 - constant column list
                "WHERE tool = ? AND payload_hash = ? AND expires_at > ? AND issued_at IS NULL",
                (tool, payload_hash, now),
            ).fetchone()
            if existing is not None:
                self._db.execute("COMMIT")
                return _from_row(existing)
            if self._open_count(now, tool) >= self._per_tool or self._open_count(now) >= self._total:
                raise SafetyProblem("write.too_many_pending")
            scrubbed, truncated = self._scrubbed(payload)
            for _ in range(_ID_RETRIES):
                pending_id = secrets.token_hex(4)
                try:
                    self._db.execute(
                        "INSERT INTO pending_approvals (id, tool, payload_hash, payload_json, truncated, "
                        "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            pending_id,
                            tool,
                            payload_hash,
                            json.dumps(scrubbed, ensure_ascii=False),
                            int(truncated),
                            now,
                            now + self._ttl,
                        ),
                    )
                    break
                except sqlite3.IntegrityError:
                    continue
            else:
                raise SafetyProblem("write.too_many_pending")
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise
        row = self.get(pending_id)
        assert row is not None  # noqa: S101 - just inserted
        return row

    def get(self, pending_id: str) -> PendingApproval | None:
        row = self._db.execute(
            f"SELECT {_COLUMNS} FROM pending_approvals WHERE id = ?",  # noqa: S608 - constant columns
            (pending_id,),
        ).fetchone()
        return _from_row(row) if row is not None else None

    def list_open(self) -> list[PendingApproval]:
        rows = self._db.execute(
            f"SELECT {_COLUMNS} FROM pending_approvals "  # noqa: S608 - constant column list
            "WHERE expires_at > ? AND issued_at IS NULL ORDER BY created_at, id",
            (self._now(),),
        ).fetchall()
        return [_from_row(r) for r in rows]

    def purge_expired(self) -> int:
        cur = self._db.execute("DELETE FROM pending_approvals WHERE expires_at <= ?", (self._now(),))
        return cur.rowcount
