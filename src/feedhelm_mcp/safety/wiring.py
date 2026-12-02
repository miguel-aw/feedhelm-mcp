"""The one place that composes a WriteGuard from settings and the shared SafetyContext.

The guard is built lazily on the first write: merely starting the server (or listing tools) must
not create the state directory, the audit file or the sqlite database. Reader and writer factories
come from the runtime (so dry-run gets a GET-only view and execute a POST-only view), which keeps
safety/ free of any tools/ import.

One write at a time: every non-dry-run call holds one lock for its whole run, so two write tools
never talk to Meta at once (bursty writes can lock an account, code 200 subcode 5258005). A
multi-step publish runs entirely inside one held lock. Dry-runs only read and are not serialized.

Across processes (the MCP server and the scheduled-post runner share one account), the same rule is
kept by a file lock in the state directory, taken around the in-process lock for Meta writes only.
Dry-runs and local queue changes never wait on it. Accepted residual: local writes may append to the
audit file while a Meta write holds the lock; each append is one O_APPEND write.
"""

import time
from collections.abc import Awaitable, Callable
from typing import Final, Protocol

import anyio

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME, AuditLog
from feedhelm_mcp.safety.context import SafetyContext
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.guard import ExecuteFn, PreviewFn, WriteGuard
from feedhelm_mcp.safety.idempotency import IdempotencyStore
from feedhelm_mcp.safety.models import WriteOutcome, WriteRequest
from feedhelm_mcp.safety.pending import PendingStore
from feedhelm_mcp.safety.permissions import preview_warning
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.process_lock import wait_lock
from feedhelm_mcp.safety.scope_cache import granted_if_fresh, read_scope_cache
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.safety.taint import TaintClock
from feedhelm_mcp.safety.write_pacer import WritePacer
from feedhelm_mcp.scheduling.store import ScheduleStore

WRITE_LOCK_NAME: Final = "write-lock"
BUSY_SCHEDULED: Final = "write.busy_scheduled"


class GuardPort(Protocol):
    """What a write tool needs from the guard."""

    async def run(
        self,
        req: WriteRequest,
        *,
        preview: PreviewFn,
        execute: ExecuteFn,
        dry_run: bool,
        confirm_token: str | None,
        idempotency_key: str | None,
    ) -> WriteOutcome: ...


class LazyGuard:
    def __init__(
        self,
        settings: Settings,
        safety: SafetyContext,
        reader_factory: Callable[[], ReadOnlyGraph],
        writer_factory: Callable[[], GraphWriter],
        *,
        lock_wait_seconds: float | None = None,
        sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock_wait = settings.write_lock_wait_seconds if lock_wait_seconds is None else lock_wait_seconds
        self._sleep = sleep
        self._monotonic = monotonic
        self._settings = settings
        self._safety = safety
        self._reader_factory = reader_factory
        self._writer_factory = writer_factory
        self._guard: WriteGuard | None = None
        self._pacer = WritePacer(settings.write_min_interval_seconds)
        self._lock = anyio.Lock()

    @property
    def taint(self) -> TaintClock:
        return self._safety.taint

    def _permission_warning(self, tool: str) -> tuple[str, dict[str, str]] | None:
        cache = read_scope_cache(self._safety.state_dir)
        granted = granted_if_fresh(cache, self._safety.clock.now().timestamp())
        return preview_warning(tool, self._settings.graph_host, granted)

    def _build(self) -> WriteGuard:
        s, safety = self._settings, self._safety
        db = open_db(safety.state_dir / SAFETY_DB_NAME)
        audit = AuditLog(
            safety.state_dir / AUDIT_FILE_NAME,
            max_bytes=s.audit_max_bytes,
            keep_files=s.audit_keep_files,
            redactor=safety.redactor,
            clock=safety.clock,
        )
        return WriteGuard(
            s,
            audit,
            PendingStore(db, safety.clock, s.approval_ttl_seconds, redactor=safety.redactor),
            IdempotencyStore(db, safety.clock, s.idempotency_window_seconds),
            safety.clock,
            self._reader_factory,
            self._writer_factory,
            db=db,
            pacer=self._pacer,
            taint=safety.taint,
            permission_warning=self._permission_warning,
            halt_store=ScheduleStore(db, safety.clock),
        )

    async def run(
        self,
        req: WriteRequest,
        *,
        preview: PreviewFn,
        execute: ExecuteFn,
        dry_run: bool,
        confirm_token: str | None,
        idempotency_key: str | None,
    ) -> WriteOutcome:
        if self._guard is None:
            self._guard = self._build()
        guard = self._guard
        if dry_run or req.local:
            return await self._run_guard(
                guard, req, preview, execute, dry_run, confirm_token, idempotency_key
            )
        async with self._lock:
            handle = await wait_lock(
                self._safety.state_dir / WRITE_LOCK_NAME, self._lock_wait, self._sleep, self._monotonic
            )
            if handle is None:
                raise SafetyProblem(BUSY_SCHEDULED)
            try:
                return await self._run_guard(
                    guard, req, preview, execute, dry_run, confirm_token, idempotency_key
                )
            finally:
                handle.release()

    @staticmethod
    async def _run_guard(
        guard: WriteGuard,
        req: WriteRequest,
        preview: PreviewFn,
        execute: ExecuteFn,
        dry_run: bool,
        confirm_token: str | None,
        idempotency_key: str | None,
    ) -> WriteOutcome:
        return await guard.run(
            req,
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key,
        )


def build_guard(
    settings: Settings,
    safety: SafetyContext,
    *,
    reader_factory: Callable[[], ReadOnlyGraph],
    writer_factory: Callable[[], GraphWriter],
    lock_wait_seconds: float | None = None,
    sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> LazyGuard:
    return LazyGuard(
        settings,
        safety,
        reader_factory,
        writer_factory,
        lock_wait_seconds=lock_wait_seconds,
        sleep=sleep,
        monotonic=monotonic,
    )
