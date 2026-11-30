"""Persisted publish jobs in safety.db: every step is written before the remote call it guards.

The row is the only memory of what was sent, so a crash or a cancelled client call can resume from
it. SQL is parameterized only. Rows hold ids, states and a masked URL; never a local path, a bucket
name, an endpoint or an unmasked public base URL.
"""

import json
import re
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from feedhelm_mcp.publish.flow import JobKind, JobSnapshot, JobState
from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, ensure_schema, open_db

PUBLISH_JOBS_DDL: Final = """
CREATE TABLE IF NOT EXISTS publish_jobs (
    job_id TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    state TEXT NOT NULL,
    expected_children INTEGER NOT NULL DEFAULT 0,
    child_ids TEXT NOT NULL DEFAULT '[]',
    container_id TEXT,
    object_key TEXT,
    public_url_masked TEXT,
    publish_sent_at REAL,
    media_id TEXT,
    config_issue TEXT,
    ai_read_back INTEGER,
    caption_attached INTEGER,
    error_kind TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS publish_jobs_hash ON publish_jobs (payload_hash, created_at);
"""

MAX_LIST: Final = 20
_JOB_ID: Final = re.compile(r"^[0-9a-f]{32}$")
_TERMINAL: Final = ("done", "failed")
_COLUMNS: Final = (
    "job_id, tool, kind, payload_hash, state, expected_children, child_ids, container_id, object_key, "
    "public_url_masked, publish_sent_at, media_id, config_issue, ai_read_back, caption_attached, "
    "error_kind, created_at, updated_at"
)


@dataclass(frozen=True)
class JobRecord(JobSnapshot):
    """A persisted job: the step machine's snapshot plus identity and read-back facts."""

    job_id: str
    tool: str
    payload_hash: str
    public_url_masked: str | None
    config_issue: str | None
    ai_read_back: bool | None
    caption_attached: bool | None
    error_kind: str | None
    created_at: float
    updated_at: float


# The column list is a module constant (no value is ever formatted into SQL), so S608 is a false positive.
_SELECT: Final = "SELECT " + _COLUMNS + " FROM publish_jobs"  # noqa: S608


def _opt_bool(value: int | None) -> bool | None:
    return None if value is None else bool(value)


def _record(row: tuple[Any, ...]) -> JobRecord:
    (job_id, tool, kind, payload_hash, state, expected, children, container, object_key, masked, sent,
     media_id, config_issue, ai, caption, error_kind, created, updated) = row  # fmt: skip
    return JobRecord(
        state=state,
        kind=kind,
        child_ids=tuple(json.loads(children)),
        expected_children=expected,
        container_id=container,
        object_key=object_key,
        publish_sent_at=sent,
        media_id=media_id,
        cleanup_wanted=False,
        job_id=job_id,
        tool=tool,
        payload_hash=payload_hash,
        public_url_masked=masked,
        config_issue=config_issue,
        ai_read_back=_opt_bool(ai),
        caption_attached=_opt_bool(caption),
        error_kind=error_kind,
        created_at=created,
        updated_at=updated,
    )


class PublishJobs:
    def __init__(self, db: sqlite3.Connection, clock: WallClock) -> None:
        self._db = db
        self._clock = clock
        ensure_schema(db, PUBLISH_JOBS_DDL)

    def _now(self) -> float:
        return self._clock.now().timestamp()

    def _state(self, job_id: str) -> JobState:
        row = self._db.execute("SELECT state FROM publish_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise ValueError("unknown job")
        state: JobState = row[0]
        return state

    def _guard(self, job_id: str, allowed: tuple[str, ...]) -> None:
        if self._state(job_id) not in allowed:
            raise ValueError("job is in a state that does not allow this step")

    def create(
        self, job_id: str, tool: str, kind: JobKind, payload_hash: str, expected_children: int
    ) -> JobRecord:
        if not _JOB_ID.match(job_id):
            raise ValueError("job_id must be 32 lowercase hex characters")
        now = self._now()
        try:
            self._db.execute(
                "INSERT INTO publish_jobs (job_id, tool, kind, payload_hash, state, expected_children, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, 'new', ?, ?, ?)",
                (job_id, tool, kind, payload_hash, expected_children, now, now),
            )
        except sqlite3.IntegrityError:
            raise ValueError("job already exists") from None
        return self._must_get(job_id)

    def _must_get(self, job_id: str) -> JobRecord:
        job = self.get(job_id)
        if job is None:
            raise ValueError("unknown job")
        return job

    def get(self, job_id: str) -> JobRecord | None:
        row = self._db.execute(_SELECT + " WHERE job_id = ?", (job_id,)).fetchone()
        return None if row is None else _record(tuple(row))

    def list_recent(self, limit: int = MAX_LIST) -> list[JobRecord]:
        rows = self._db.execute(
            _SELECT + " ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (max(1, min(limit, MAX_LIST)),),
        ).fetchall()
        return [_record(tuple(r)) for r in rows]

    def find_open_by_hash(self, payload_hash: str, window_seconds: int) -> JobRecord | None:
        row = self._db.execute(
            _SELECT + " WHERE payload_hash = ? AND state != 'failed' "
            "AND created_at >= ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (payload_hash, self._now() - window_seconds),
        ).fetchone()
        return None if row is None else _record(tuple(row))

    def add_child(self, job_id: str, child_id: str) -> None:
        self._guard(job_id, ("new", "uploaded"))  # a local-file carousel uploads its pictures first
        row = self._db.execute("SELECT child_ids FROM publish_jobs WHERE job_id = ?", (job_id,)).fetchone()
        children = [*json.loads(row[0]), child_id]
        self._db.execute(
            "UPDATE publish_jobs SET child_ids = ?, updated_at = ? WHERE job_id = ?",
            (json.dumps(children), self._now(), job_id),
        )

    def mark_uploaded(self, job_id: str, object_key: str, public_url_masked: str) -> None:
        self._guard(job_id, ("new",))
        self._db.execute(
            "UPDATE publish_jobs SET state = 'uploaded', object_key = ?, public_url_masked = ?, "
            "updated_at = ? WHERE job_id = ?",
            (object_key, public_url_masked, self._now(), job_id),
        )

    def mark_resumable_uploaded(self, job_id: str) -> None:
        """Route B only: the file reached the container (no object key, no bucket)."""
        self._guard(job_id, ("container_created",))
        self._db.execute(
            "UPDATE publish_jobs SET state = 'uploaded', updated_at = ? WHERE job_id = ?",
            (self._now(), job_id),
        )

    def set_container(self, job_id: str, container_id: str) -> None:
        self._guard(job_id, ("new", "uploaded"))
        self._db.execute(
            "UPDATE publish_jobs SET state = 'container_created', container_id = ?, updated_at = ? "
            "WHERE job_id = ?",
            (container_id, self._now(), job_id),
        )

    def mark_processing(self, job_id: str) -> None:
        self._guard(job_id, ("uploaded", "container_created", "processing"))
        self._db.execute(
            "UPDATE publish_jobs SET state = 'processing', updated_at = ? WHERE job_id = ?",
            (self._now(), job_id),
        )

    def mark_publish_sent(self, job_id: str) -> None:
        """Record the intent to publish BEFORE the POST; single-shot by construction."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            row = self._db.execute(
                "SELECT state, publish_sent_at FROM publish_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if row is None:
                raise ValueError("unknown job")
            if row[1] is not None:
                raise ValueError("publish was already sent for this job")
            if row[0] not in ("uploaded", "container_created", "processing"):
                raise ValueError("job is in a state that does not allow this step")
            now = self._now()
            self._db.execute(
                "UPDATE publish_jobs SET state = 'publishing', publish_sent_at = ?, updated_at = ? "
                "WHERE job_id = ?",
                (now, now, job_id),
            )
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def mark_published(self, job_id: str, media_id: str, config_issue: str | None) -> None:
        self._guard(job_id, ("publishing", "unknown"))
        self._db.execute(
            "UPDATE publish_jobs SET state = 'published', media_id = ?, config_issue = ?, "
            "updated_at = ? WHERE job_id = ?",
            (media_id, config_issue, self._now(), job_id),
        )

    def mark_verified(self, job_id: str, ai_read_back: bool | None, caption_attached: bool | None) -> None:
        self._guard(job_id, ("published",))
        self._db.execute(
            "UPDATE publish_jobs SET state = 'verified', ai_read_back = ?, caption_attached = ?, "
            "updated_at = ? WHERE job_id = ?",
            (None if ai_read_back is None else int(ai_read_back),
             None if caption_attached is None else int(caption_attached),
             self._now(), job_id),
        )  # fmt: skip

    def mark_done(self, job_id: str) -> None:
        self._guard(job_id, ("published", "verified"))
        self._db.execute(
            "UPDATE publish_jobs SET state = 'done', updated_at = ? WHERE job_id = ?", (self._now(), job_id)
        )

    def mark_failed(self, job_id: str, error_kind: str) -> None:
        self._guard(job_id, tuple(s for s in _ALL_STATES if s not in _TERMINAL))
        self._db.execute(
            "UPDATE publish_jobs SET state = 'failed', error_kind = ?, updated_at = ? WHERE job_id = ?",
            (error_kind, self._now(), job_id),
        )

    def mark_unknown(self, job_id: str, error_kind: str) -> None:
        self._guard(job_id, tuple(s for s in _ALL_STATES if s not in _TERMINAL))
        self._db.execute(
            "UPDATE publish_jobs SET state = 'unknown', error_kind = ?, updated_at = ? WHERE job_id = ?",
            (error_kind, self._now(), job_id),
        )


_ALL_STATES: Final = (
    "new",
    "uploaded",
    "container_created",
    "processing",
    "publishing",
    "published",
    "verified",
    "unknown",
    "done",
    "failed",
)


class LazyPublishJobs:
    """Opens safety.db on first use only, so listing tools never creates the state directory."""

    def __init__(self, state_dir_fn: Callable[[], Path], clock: WallClock) -> None:
        self._state_dir_fn = state_dir_fn
        self._clock = clock
        self._store: PublishJobs | None = None

    def store(self) -> PublishJobs:
        if self._store is None:
            self._store = PublishJobs(open_db(self._state_dir_fn() / SAFETY_DB_NAME), self._clock)
        return self._store


def new_job_id() -> str:
    return uuid.uuid4().hex
