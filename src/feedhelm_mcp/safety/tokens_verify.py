"""Server-side token check. Importable by the guard; it can only consume, never mint.

The single-use rule is one atomic conditional UPDATE: exactly one caller sees rowcount 1.
Only sha256 of a token is stored. Hashes are compared by SQL equality (research-approved).
"""

import hashlib
import sqlite3
from typing import Final, Literal

from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.store import ensure_schema

type ConsumeResult = Literal["accepted", "expired", "used", "changed", "unknown"]

TOKENS_DDL: Final = """
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    pending_id TEXT NOT NULL UNIQUE,
    tool TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used_at REAL
);
"""


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", errors="replace")).hexdigest()


def consume(
    db: sqlite3.Connection, clock: WallClock, token: str, tool: str, payload_hash: str
) -> ConsumeResult:
    ensure_schema(db, TOKENS_DDL)
    now = clock.now().timestamp()
    token_hash = hash_token(token)
    accepted = db.execute(
        "UPDATE tokens SET used_at = ? WHERE token_hash = ? AND tool = ? AND payload_hash = ? "
        "AND used_at IS NULL AND expires_at > ?",
        (now, token_hash, tool, payload_hash, now),
    )
    if accepted.rowcount == 1:
        return "accepted"
    row = db.execute(
        "SELECT tool, payload_hash, used_at, expires_at FROM tokens WHERE token_hash = ?", (token_hash,)
    ).fetchone()
    if row is None:
        return "unknown"
    if row[0] != tool or row[1] != payload_hash:
        return "changed"
    if row[2] is not None:
        return "used"
    return "expired"
