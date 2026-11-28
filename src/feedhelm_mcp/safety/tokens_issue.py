"""Token issuer. Imported ONLY by cli/ (a person-run command); an AST test enforces it.

Nothing the model can call may import this module. The token is 128-bit random, shown once
to the person, and only its sha256 is stored. It is never derived from the pending id.
"""

import secrets
import sqlite3
from typing import Final, Literal

from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.pending import PENDING_DDL
from feedhelm_mcp.safety.store import ensure_schema
from feedhelm_mcp.safety.tokens_verify import TOKENS_DDL, hash_token

TOKEN_BYTES: Final = 16


class PendingUnavailable(Exception):
    """The pending approval cannot be approved: unknown id, expired, or already approved."""

    def __init__(self, reason: Literal["unknown", "expired", "issued"]) -> None:
        super().__init__(f"pending approval unavailable: {reason}")
        self.reason: Literal["unknown", "expired", "issued"] = reason


def _fresh_token(pending_id: str) -> str:
    while True:
        token = secrets.token_urlsafe(TOKEN_BYTES)
        if pending_id not in token:  # the pending id is public; keep it visibly unrelated
            return token


def issue(db: sqlite3.Connection, clock: WallClock, pending_id: str, ttl_seconds: int) -> str:
    ensure_schema(db, PENDING_DDL)
    ensure_schema(db, TOKENS_DDL)
    now = clock.now().timestamp()
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute(
            "SELECT tool, payload_hash, expires_at, issued_at FROM pending_approvals WHERE id = ?",
            (pending_id,),
        ).fetchone()
        if row is None:
            raise PendingUnavailable("unknown")
        if row[3] is not None:
            raise PendingUnavailable("issued")
        if row[2] <= now:
            raise PendingUnavailable("expired")
        token = _fresh_token(pending_id)
        db.execute(
            "INSERT INTO tokens (token_hash, pending_id, tool, payload_hash, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (hash_token(token), pending_id, row[0], row[1], now, now + ttl_seconds),
        )
        db.execute("UPDATE pending_approvals SET issued_at = ? WHERE id = ?", (now, pending_id))
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    return token
