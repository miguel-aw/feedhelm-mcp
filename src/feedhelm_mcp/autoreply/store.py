"""The comment inbox in its own autoreply.db: dedupe, guarded transitions, intents, retention.

Comment text is untrusted third-party data and personal data: it is capped at ingest, purged after
the retention days, and only a hash survives. Every transition is one state-guarded UPDATE inside
BEGIN IMMEDIATE, so a race between two processes is decided by the row count. SQL is parameterized
only; ids are checked as digits before they reach it. Caps are counted from `intent_at` in this
table, never from the audit file. No text and no i18n here: codes and keys only.
"""

import hashlib
import os
import re
import sqlite3
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from feedhelm_mcp.autoreply.digest import DigestCounts
from feedhelm_mcp.autoreply.model import STORED_TEXT_MAX, InboxRow, InboxState, Intent, Tier
from feedhelm_mcp.autoreply.paths import autoreply_dir, db_path
from feedhelm_mcp.autoreply.screens import normalize
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.safety.store import ensure_schema, open_db

DDL: Final = """
CREATE TABLE IF NOT EXISTS comment_inbox (
    comment_id    TEXT PRIMARY KEY,
    media_id      TEXT NOT NULL,
    ig_user_id    TEXT NOT NULL,
    username_key  TEXT,
    text          TEXT,
    text_len      INTEGER NOT NULL DEFAULT 0,
    text_sha      TEXT,
    commented_at  REAL NOT NULL,
    first_seen_at REAL NOT NULL,
    updated_at    REAL NOT NULL,
    state         TEXT NOT NULL CHECK (state IN
        ('skipped','waiting','matched','sending','replied','unknown','failed','handled','drafted')),
    reason        TEXT,
    rule_id       TEXT,
    tier          TEXT NOT NULL DEFAULT 'rules',
    reply_hash    TEXT,
    draft_text    TEXT,
    intent_at     REAL,
    replied_at    REAL,
    reply_id      TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS inbox_state ON comment_inbox (state, commented_at);
CREATE INDEX IF NOT EXISTS inbox_intent ON comment_inbox (intent_at);
CREATE INDEX IF NOT EXISTS inbox_user ON comment_inbox (username_key, intent_at);
CREATE TABLE IF NOT EXISTS autoreply_media (
    media_id TEXT PRIMARY KEY, comments_count INTEGER, last_polled_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS autoreply_state (
    key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL
);
"""

_COLUMNS: Final = (
    "comment_id, media_id, ig_user_id, username_key, text, text_len, text_sha, commented_at, "
    "first_seen_at, updated_at, state, reason, rule_id, tier, reply_hash, draft_text, intent_at, "
    "replied_at, reply_id, attempts"
)
# The column list is a module constant (no value is ever formatted into SQL), so S608 is a false positive.
_SELECT: Final = "SELECT " + _COLUMNS + " FROM comment_inbox"  # noqa: S608
_COMMENT_ID: Final = re.compile(r"\d{1,32}")
_FINISHED_SQL: Final = "('skipped','replied','failed','handled','unknown','drafted')"
_TEXT_SHA_LENGTH: Final = 16
_DAY: Final = 86400
_PRIVATE_DIR_MODE: Final = 0o700

KEY_INBOX_FULL_AT: Final = "inbox_full_at"


class IngestResult(StrEnum):
    NEW = "new"
    DUPLICATE = "duplicate"
    FULL = "full"


@dataclass(frozen=True)
class StoreLimits:
    max_age_seconds: int
    retention_days: int
    row_keep_days: int
    max_rows: int

    @classmethod
    def from_settings(cls, settings: Settings) -> "StoreLimits":
        return cls(
            max_age_seconds=settings.autoreply_max_age_hours * 3600,
            retention_days=settings.autoreply_retention_days,
            row_keep_days=settings.autoreply_row_keep_days,
            max_rows=settings.autoreply_max_rows,
        )


def _row(values: Sequence[Any]) -> InboxRow:
    (cid, media, ig, user, text, tlen, tsha, commented, seen, updated, state, reason, rule, tier,
     rhash, draft, intent, replied, reply_id, attempts) = values  # fmt: skip
    return InboxRow(
        comment_id=cid,
        media_id=media,
        ig_user_id=ig,
        username_key=user,
        text=text,
        text_len=tlen,
        text_sha=tsha,
        commented_at=commented,
        first_seen_at=seen,
        updated_at=updated,
        state=InboxState(state),
        reason=reason,
        rule_id=rule,
        tier="ai" if tier == "ai" else "rules",
        reply_hash=rhash,
        draft_text=draft,
        intent_at=intent,
        replied_at=replied,
        reply_id=reply_id,
        attempts=attempts,
    )


class AutoreplyStore:
    def __init__(self, db: sqlite3.Connection, clock: Callable[[], float], limits: StoreLimits) -> None:
        self._db = db
        self._clock = clock
        self._limits = limits
        self.ensure_schema()

    @classmethod
    def open(cls, state_dir: Path, clock: Callable[[], float], limits: StoreLimits) -> "AutoreplyStore":
        """Open (creating the private folder and file) the inbox. Only call when the feature is on."""
        folder = autoreply_dir(state_dir)
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform != "win32":
            os.chmod(folder, _PRIVATE_DIR_MODE)
        return cls(open_db(db_path(state_dir)), clock, limits)

    def ensure_schema(self) -> None:
        ensure_schema(self._db, DDL)

    def close(self) -> None:
        self._db.close()

    def _now(self) -> float:
        return self._clock()

    @contextmanager
    def _tx(self) -> Iterator[None]:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def _update(self, sql: str, params: Sequence[Any]) -> bool:
        with self._tx():
            return self._db.execute(sql, params).rowcount == 1

    # reads

    def get(self, comment_id: str) -> InboxRow | None:
        row = self._db.execute(_SELECT + " WHERE comment_id = ?", (comment_id,)).fetchone()
        return None if row is None else _row(tuple(row))

    def rows_in_states(self, states: Sequence[InboxState], limit: int = 500) -> list[InboxRow]:
        marks = ",".join("?" for _ in states)
        rows = self._db.execute(
            _SELECT + f" WHERE state IN ({marks}) ORDER BY commented_at, comment_id LIMIT ?",
            (*[s.value for s in states], limit),
        ).fetchall()
        return [_row(tuple(r)) for r in rows]

    def inbox_page(
        self, states: Sequence[InboxState] | None, limit: int, after_id: str | None = None
    ) -> list[InboxRow]:
        """A page of rows, oldest comment first. `after_id` continues after that row (a cursor the
        caller got from the previous page); an id that no longer exists yields an empty page."""
        where: list[str] = []
        params: list[Any] = []
        if states:
            where.append("state IN (" + ",".join("?" for _ in states) + ")")
            params += [s.value for s in states]
        if after_id is not None:
            if not _COMMENT_ID.fullmatch(after_id):
                return []
            where.append(
                "(commented_at, comment_id) > "
                "(SELECT commented_at, comment_id FROM comment_inbox WHERE comment_id = ?)"
            )
            params.append(after_id)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        rows = self._db.execute(
            _SELECT + clause + " ORDER BY commented_at, comment_id LIMIT ?", (*params, limit)
        ).fetchall()
        return [_row(tuple(r)) for r in rows]

    def count_rows(self) -> int:
        return int(self._db.execute("SELECT COUNT(*) FROM comment_inbox").fetchone()[0])

    def intents(self, since: float, tier: Tier | None = None) -> list[Intent]:
        """Used send slots at or after `since`, oldest first. A crashed send still counts."""
        sql = (
            "SELECT intent_at, tier, username_key, media_id FROM comment_inbox "
            "WHERE intent_at IS NOT NULL AND intent_at >= ?"
        )
        params: list[Any] = [since]
        if tier is not None:
            sql += " AND tier = ?"
            params.append(tier)
        rows = self._db.execute(sql + " ORDER BY intent_at", params).fetchall()
        return [
            Intent(at=r[0], tier="ai" if r[1] == "ai" else "rules", username_key=r[2], media_id=r[3])
            for r in rows
        ]

    def counts(self, since: float) -> DigestCounts:
        def one(sql: str, *params: Any) -> int:
            return int(self._db.execute(sql, params).fetchone()[0])

        return DigestCounts(
            new=one("SELECT COUNT(*) FROM comment_inbox WHERE first_seen_at >= ?", since),
            answered=one(
                "SELECT COUNT(*) FROM comment_inbox WHERE state='replied' AND replied_at >= ?", since
            ),
            waiting=one("SELECT COUNT(*) FROM comment_inbox WHERE state='waiting'"),
            skipped=one(
                "SELECT COUNT(*) FROM comment_inbox WHERE state='skipped' AND updated_at >= ?", since
            ),
            needs_human=one(
                "SELECT COUNT(*) FROM comment_inbox WHERE state='waiting' AND reason LIKE 'needs_human:%'"
            ),
        )

    # writes

    def ingest(
        self,
        *,
        comment_id: str,
        media_id: str,
        ig_user_id: str,
        username_key: str | None,
        text: str | None,
        commented_at: float,
        state: InboxState = InboxState.WAITING,
        reason: str | None = None,
        rule_id: str | None = None,
        reply_hash: str | None = None,
        tier: Tier = "rules",
    ) -> IngestResult:
        """Insert a new comment once. A repeat id is a duplicate; a full inbox stops ingestion."""
        if not _COMMENT_ID.fullmatch(comment_id):
            raise ValueError("comment id must be digits")
        now = self._now()
        stored = None if text is None else text[:STORED_TEXT_MAX]
        sha = (
            None if text is None else hashlib.sha256(normalize(text).encode()).hexdigest()[:_TEXT_SHA_LENGTH]
        )
        with self._tx():
            if self._db.execute("SELECT 1 FROM comment_inbox WHERE comment_id = ?", (comment_id,)).fetchone():
                return IngestResult.DUPLICATE
            if self._db.execute("SELECT COUNT(*) FROM comment_inbox").fetchone()[0] >= self._limits.max_rows:
                self._db.execute(
                    "INSERT INTO autoreply_state (key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                    (KEY_INBOX_FULL_AT, str(now), now),
                )
                return IngestResult.FULL
            self._db.execute(
                "INSERT INTO comment_inbox (comment_id, media_id, ig_user_id, username_key, text, "
                "text_len, text_sha, commented_at, first_seen_at, updated_at, state, reason, rule_id, "
                "tier, reply_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    comment_id,
                    media_id,
                    ig_user_id,
                    username_key,
                    stored,
                    0 if text is None else len(text),
                    sha,
                    commented_at,
                    now,
                    now,
                    state.value,
                    reason,
                    rule_id,
                    tier,
                    reply_hash,
                ),
            )
        return IngestResult.NEW

    def set_matched(
        self, comment_id: str, rule_id: str, reply_hash: str, reply_text: str | None = None
    ) -> bool:
        """waiting -> matched. The rendered reply (rule text plus a validated name) rides along so the
        sender can replay exactly what was hashed; it is purged with the other text."""
        return self._update(
            "UPDATE comment_inbox SET state='matched', rule_id=?, reply_hash=?, draft_text=?, updated_at=? "
            "WHERE comment_id=? AND state='waiting'",
            (rule_id, reply_hash, reply_text, self._now(), comment_id),
        )

    def set_drafted(self, comment_id: str, reply_hash: str, draft_text: str) -> bool:
        """waiting -> drafted (Tier 3 draft mode): the checked draft waits for the person; nothing is sent."""
        return self._update(
            "UPDATE comment_inbox SET state='drafted', tier='ai', reason=NULL, reply_hash=?, draft_text=?, "
            "updated_at=? WHERE comment_id=? AND state='waiting'",
            (reply_hash, draft_text, self._now(), comment_id),
        )

    def set_matched_ai(self, comment_id: str, reply_hash: str, reply_text: str) -> bool:
        """waiting -> matched with tier ai (Tier 3 send mode). Only the AI pass sends such a row."""
        return self._update(
            "UPDATE comment_inbox SET state='matched', tier='ai', reason=NULL, rule_id=NULL, reply_hash=?, "
            "draft_text=?, updated_at=? WHERE comment_id=? AND state='waiting'",
            (reply_hash, reply_text, self._now(), comment_id),
        )

    def mark_triaged(self, comment_id: str, reason: str) -> bool:
        """Record that rules looked at a waiting row and found nothing; it stays waiting for the person."""
        return self._update(
            "UPDATE comment_inbox SET reason=?, updated_at=? WHERE comment_id=? AND state='waiting'",
            (reason, self._now(), comment_id),
        )

    def mark_needs_human(self, comment_id: str, reason: str) -> bool:
        """Park a comment for the person: it goes (back) to waiting with a plain reason and no reply text."""
        return self._update(
            "UPDATE comment_inbox SET state='waiting', reason=?, rule_id=NULL, reply_hash=NULL, "
            "draft_text=NULL, updated_at=? WHERE comment_id=? AND state IN ('waiting','matched','drafted')",
            (reason, self._now(), comment_id),
        )

    def mark_skipped(self, comment_id: str, reason: str, rule_id: str | None = None) -> bool:
        return self._update(
            "UPDATE comment_inbox SET state='skipped', reason=?, rule_id=COALESCE(?, rule_id), "
            "draft_text=NULL, updated_at=? "
            "WHERE comment_id=? AND state IN ('waiting','matched','drafted')",
            (reason, rule_id, self._now(), comment_id),
        )

    def mark_handled(self, comment_id: str) -> bool:
        return self._update(
            "UPDATE comment_inbox SET state='handled', updated_at=? "
            "WHERE comment_id=? AND state IN ('waiting','matched','drafted','unknown','failed')",
            (self._now(), comment_id),
        )

    def claim_for_send(self, comment_id: str, reply_hash: str) -> bool:
        """matched -> sending, recording the intent in one transaction. True means this caller owns it."""
        now = self._now()
        return self._update(
            "UPDATE comment_inbox SET state='sending', intent_at=?, attempts=attempts+1, reply_hash=?, "
            "updated_at=? WHERE comment_id=? AND state='matched'",
            (now, reply_hash, now, comment_id),
        )

    def refund_to_matched(self, comment_id: str) -> bool:
        """sending -> matched, only when the caller proved nothing was sent."""
        return self._update(
            "UPDATE comment_inbox SET state='matched', intent_at=NULL, attempts=MAX(attempts-1, 0), "
            "updated_at=? WHERE comment_id=? AND state='sending'",
            (self._now(), comment_id),
        )

    def finish_replied(self, comment_id: str, reply_id: str | None) -> bool:
        now = self._now()
        return self._update(
            "UPDATE comment_inbox SET state='replied', reply_id=?, replied_at=?, updated_at=? "
            "WHERE comment_id=? AND state='sending'",
            (reply_id, now, now, comment_id),
        )

    def finish_failed(self, comment_id: str, reason: str) -> bool:
        return self._update(
            "UPDATE comment_inbox SET state='failed', reason=?, updated_at=? "
            "WHERE comment_id=? AND state='sending'",
            (reason, self._now(), comment_id),
        )

    def mark_unknown(self, comment_id: str) -> bool:
        return self._update(
            "UPDATE comment_inbox SET state='unknown', updated_at=? WHERE comment_id=? AND state='sending'",
            (self._now(), comment_id),
        )

    def prune(self) -> None:
        """Purge old text, then delete finished rows past the keep days (never inside the answer window)."""
        now = self._now()
        with self._tx():
            self._db.execute(
                "UPDATE comment_inbox SET text=NULL, draft_text=NULL "
                "WHERE first_seen_at < ? AND (text IS NOT NULL OR draft_text IS NOT NULL)",
                (now - self._limits.retention_days * _DAY,),
            )
            horizon = now - max(self._limits.row_keep_days * _DAY, self._limits.max_age_seconds)
            self._db.execute(
                f"DELETE FROM comment_inbox WHERE state IN {_FINISHED_SQL} AND commented_at < ?",  # noqa: S608
                (horizon,),
            )

    # small key-value state and the poll cursor

    def kv_get(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM autoreply_state WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def kv_set(self, key: str, value: str) -> None:
        self._update(
            "INSERT INTO autoreply_state (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, value, self._now()),
        )

    def kv_delete(self, key: str) -> None:
        with self._tx():
            self._db.execute("DELETE FROM autoreply_state WHERE key = ?", (key,))

    def media_get(self, media_id: str) -> tuple[int | None, float] | None:
        row = self._db.execute(
            "SELECT comments_count, last_polled_at FROM autoreply_media WHERE media_id = ?", (media_id,)
        ).fetchone()
        return None if row is None else (row[0], row[1])

    def media_set(self, media_id: str, comments_count: int | None) -> None:
        self._update(
            "INSERT INTO autoreply_media (media_id, comments_count, last_polled_at) VALUES (?, ?, ?) "
            "ON CONFLICT(media_id) DO UPDATE SET comments_count = excluded.comments_count, "
            "last_polled_at = excluded.last_polled_at",
            (media_id, comments_count, self._now()),
        )
