"""The schedule queue in safety.db: one source of truth for the MCP server and the runner.

Every transition is one state-guarded UPDATE inside BEGIN IMMEDIATE, so a race between two
processes is decided by the row count, never by timing. SQL is parameterized only; no text and no
i18n here (message keys only).
"""

import json
import sqlite3
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Final

from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.store import ensure_schema
from feedhelm_mcp.scheduling.model import (
    CancelResult,
    InsertResult,
    NewSchedule,
    RescheduleResult,
    RunnerKey,
    ScheduledItem,
    ScheduleState,
)

SCHEDULE_DDL: Final = """
CREATE TABLE IF NOT EXISTS scheduled_posts (
    schedule_id TEXT PRIMARY KEY,
    replay_tool TEXT NOT NULL,
    kind TEXT NOT NULL,
    args_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    request_key TEXT NOT NULL UNIQUE,
    scheduled_at REAL NOT NULL,
    display_tz TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN
        ('queued','running','published','failed','missed','cancelled','unknown')),
    ig_user_id TEXT NOT NULL,
    after_untrusted_read INTEGER NOT NULL DEFAULT 0,
    spool_name TEXT,
    job_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    media_id TEXT,
    error_key TEXT,
    late_seconds INTEGER,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    claimed_at REAL,
    finished_at REAL,
    reported_at REAL
);
CREATE INDEX IF NOT EXISTS scheduled_due ON scheduled_posts (state, scheduled_at);
CREATE TABLE IF NOT EXISTS runner_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""

_COLUMNS: Final = (
    "schedule_id, replay_tool, kind, args_json, payload_hash, request_key, scheduled_at, display_tz, "
    "state, ig_user_id, after_untrusted_read, spool_name, job_id, attempts, media_id, error_key, "
    "late_seconds, created_at, updated_at, claimed_at, finished_at, reported_at"
)
# The column list is a module constant (no value is ever formatted into SQL), so S608 is a false positive.
_SELECT: Final = "SELECT " + _COLUMNS + " FROM scheduled_posts"  # noqa: S608
_PENDING: Final = ("queued", "running")
_TERMINAL_SQL: Final = "('published','failed','missed','cancelled','unknown')"
_FINAL_TARGETS: Final = (ScheduleState.PUBLISHED, ScheduleState.FAILED, ScheduleState.UNKNOWN)


def _item(row: Sequence[Any]) -> ScheduledItem:
    (sid, tool, kind, args, phash, rkey, at, tz, state, ig, taint, spool, job, attempts, media, error,
     late, created, updated, claimed, finished, reported) = row  # fmt: skip
    return ScheduledItem(
        schedule_id=sid,
        replay_tool=tool,
        kind=kind,
        args=json.loads(args),
        payload_hash=phash,
        request_key=rkey,
        scheduled_at=at,
        display_tz=tz,
        state=ScheduleState(state),
        ig_user_id=ig,
        after_untrusted_read=bool(taint),
        spool_name=spool,
        job_id=job,
        attempts=attempts,
        media_id=media,
        error_key=error,
        late_seconds=late,
        created_at=created,
        updated_at=updated,
        claimed_at=claimed,
        finished_at=finished,
        reported_at=reported,
    )


class ScheduleStore:
    def __init__(self, db: sqlite3.Connection, clock: WallClock) -> None:
        self._db = db
        self._clock = clock
        ensure_schema(db, SCHEDULE_DDL)

    def _now(self) -> float:
        return self._clock.now().timestamp()

    def now(self) -> float:
        """The store clock as epoch seconds (what halts and blocks are measured against)."""
        return self._now()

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

    def get(self, schedule_id: str) -> ScheduledItem | None:
        row = self._db.execute(_SELECT + " WHERE schedule_id = ?", (schedule_id,)).fetchone()
        return None if row is None else _item(tuple(row))

    def _by_request_key(self, request_key: str) -> ScheduledItem | None:
        row = self._db.execute(_SELECT + " WHERE request_key = ?", (request_key,)).fetchone()
        return None if row is None else _item(tuple(row))

    def list_items(self, include_done: bool = False) -> list[ScheduledItem]:
        pending = self._db.execute(
            _SELECT + " WHERE state IN ('queued','running') ORDER BY scheduled_at, rowid"
        ).fetchall()
        items = [_item(tuple(r)) for r in pending]
        if include_done:
            done = self._db.execute(
                _SELECT
                + " WHERE state IN "
                + _TERMINAL_SQL
                + " ORDER BY COALESCE(finished_at, updated_at) DESC, rowid DESC"
            ).fetchall()
            items += [_item(tuple(r)) for r in done]
        return items

    def due(self, now: float, limit: int) -> list[ScheduledItem]:
        rows = self._db.execute(
            _SELECT + " WHERE state = 'queued' AND scheduled_at <= ? ORDER BY scheduled_at, rowid LIMIT ?",
            (now, limit),
        ).fetchall()
        return [_item(tuple(r)) for r in rows]

    def unreported(self) -> list[ScheduledItem]:
        rows = self._db.execute(
            _SELECT + " WHERE state IN " + _TERMINAL_SQL + " AND reported_at IS NULL "
            "ORDER BY COALESCE(finished_at, updated_at), rowid"
        ).fetchall()
        return [_item(tuple(r)) for r in rows]

    def missed_spool_due(self, cutoff: float) -> list[ScheduledItem]:
        rows = self._db.execute(
            _SELECT + " WHERE state = 'missed' AND spool_name IS NOT NULL AND finished_at < ? ORDER BY rowid",
            (cutoff,),
        ).fetchall()
        return [_item(tuple(r)) for r in rows]

    # writes

    def insert(self, new: NewSchedule) -> InsertResult:
        existing = self._by_request_key(new.request_key)
        if existing is not None:
            return InsertResult(existing, duplicate=True)
        schedule_id = new.schedule_id or uuid.uuid4().hex
        now = self._now()
        try:
            with self._tx():
                self._db.execute(
                    "INSERT INTO scheduled_posts (schedule_id, replay_tool, kind, args_json, payload_hash, "
                    "request_key, scheduled_at, display_tz, state, ig_user_id, after_untrusted_read, "
                    "spool_name, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?)",
                    (
                        schedule_id, new.replay_tool, new.kind,
                        json.dumps(new.args, sort_keys=True, ensure_ascii=False),
                        new.payload_hash, new.request_key, new.scheduled_at, new.display_tz,
                        new.ig_user_id, int(new.after_untrusted_read), new.spool_name, now, now,
                    ),
                )  # fmt: skip
        except sqlite3.IntegrityError:
            raced = self._by_request_key(new.request_key)
            if raced is None:
                raise
            return InsertResult(raced, duplicate=True)
        created = self.get(schedule_id)
        if created is None:
            raise RuntimeError("inserted row not found")
        return InsertResult(created, duplicate=False)

    def claim(self, schedule_id: str, job_id: str) -> bool:
        now = self._now()
        return self._update(
            "UPDATE scheduled_posts SET state = 'running', job_id = ?, attempts = attempts + 1, "
            "claimed_at = ?, updated_at = ? WHERE schedule_id = ? AND state = 'queued'",
            (job_id, now, now, schedule_id),
        )

    def finish(
        self,
        schedule_id: str,
        to: ScheduleState,
        *,
        media_id: str | None = None,
        error_key: str | None = None,
        late_seconds: int | None = None,
    ) -> bool:
        if to not in _FINAL_TARGETS:
            raise ValueError("finish needs published, failed or unknown")
        now = self._now()
        return self._update(
            "UPDATE scheduled_posts SET state = ?, media_id = ?, error_key = ?, late_seconds = ?, "
            "finished_at = ?, updated_at = ? WHERE schedule_id = ? AND state = 'running'",
            (to.value, media_id, error_key, late_seconds, now, now, schedule_id),
        )

    def mark_missed(self, schedule_id: str, error_key: str) -> bool:
        now = self._now()
        return self._update(
            "UPDATE scheduled_posts SET state = 'missed', error_key = ?, finished_at = ?, updated_at = ? "
            "WHERE schedule_id = ? AND state = 'queued'",
            (error_key, now, now, schedule_id),
        )

    def requeue(self, schedule_id: str, *, refund_attempt: bool = False) -> bool:
        """Back to queued. `refund_attempt` is for a stop before anything was sent (a cap, a lock)."""
        return self._update(
            "UPDATE scheduled_posts SET state = 'queued', claimed_at = NULL, updated_at = ?, "
            "attempts = CASE WHEN ? THEN MAX(attempts - 1, 0) ELSE attempts END "
            "WHERE schedule_id = ? AND state = 'running'",
            (self._now(), int(refund_attempt), schedule_id),
        )

    def cancel(self, schedule_id: str, reason_key: str) -> CancelResult:
        now = self._now()
        if self._update(
            "UPDATE scheduled_posts SET state = 'cancelled', error_key = ?, finished_at = ?, updated_at = ? "
            "WHERE schedule_id = ? AND state = 'queued'",
            (reason_key, now, now, schedule_id),
        ):
            return CancelResult.CANCELLED
        item = self.get(schedule_id)
        if item is None:
            return CancelResult.NOT_FOUND
        return CancelResult.RUNNING if item.state is ScheduleState.RUNNING else CancelResult.ALREADY_DONE

    def cancel_all_queued(self, reason_key: str) -> int:
        now = self._now()
        with self._tx():
            return self._db.execute(
                "UPDATE scheduled_posts SET state = 'cancelled', error_key = ?, finished_at = ?, "
                "updated_at = ? WHERE state = 'queued'",
                (reason_key, now, now),
            ).rowcount

    def reschedule(self, schedule_id: str, new_at: float, display_tz: str) -> RescheduleResult:
        if self._update(
            "UPDATE scheduled_posts SET state = 'queued', scheduled_at = ?, display_tz = ?, "
            "error_key = NULL, finished_at = NULL, reported_at = NULL, late_seconds = NULL, updated_at = ? "
            "WHERE schedule_id = ? AND state IN ('queued','missed')",
            (new_at, display_tz, self._now(), schedule_id),
        ):
            return RescheduleResult.RESCHEDULED
        if self.get(schedule_id) is None:
            return RescheduleResult.NOT_FOUND
        return RescheduleResult.NOT_ALLOWED

    def mark_reported(self, schedule_ids: Sequence[str]) -> None:
        if not schedule_ids:
            return
        now = self._now()
        with self._tx():
            self._db.executemany(
                "UPDATE scheduled_posts SET reported_at = ? WHERE schedule_id = ? AND reported_at IS NULL",
                [(now, sid) for sid in schedule_ids],
            )

    # runner state

    def runner_get(self, key: RunnerKey) -> str | None:
        row = self._db.execute("SELECT value FROM runner_state WHERE key = ?", (key.value,)).fetchone()
        return None if row is None else str(row[0])

    def runner_set(self, key: RunnerKey, value: str) -> None:
        with self._tx():
            self._db.execute(
                "INSERT INTO runner_state (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (key.value, value, self._now()),
            )

    def runner_delete(self, key: RunnerKey) -> None:
        with self._tx():
            self._db.execute("DELETE FROM runner_state WHERE key = ?", (key.value,))

    def clear_runner_state(self) -> None:
        with self._tx():
            self._db.execute("DELETE FROM runner_state")
