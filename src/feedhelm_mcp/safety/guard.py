"""WriteGuard: the one pipeline every write goes through, so no tool can skip a step.

Order: capability recheck, canonical hash, dry-run, idempotency, auto/confirm approval,
audit `started`, execute exactly once, terminal audit. Dependencies are injected; there are no
globals. This module must never import the token issuer (AST-tested): it can only consume.
"""

import contextlib
import hashlib
import sqlite3
from collections.abc import Awaitable, Callable
from typing import Final

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.block_signal import block_reason, is_token_rejection
from feedhelm_mcp.safety.audit import AuditEntry, AuditEvent, AuditLog, AuditWriteError
from feedhelm_mcp.safety.caps import CapPolicy, check_caps
from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.gate import require_capability
from feedhelm_mcp.safety.idempotency import FinishState, IdempotencyStore
from feedhelm_mcp.safety.models import Preview, WriteOutcome, WriteRequest
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.safety.pending import PendingStore
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.taint import TaintClock
from feedhelm_mcp.safety.tokens_verify import consume
from feedhelm_mcp.safety.write_pacer import WriteBlocked, WritePacer, classify_outcome
from feedhelm_mcp.scheduling import meta_halt
from feedhelm_mcp.scheduling.store import ScheduleStore

type PreviewFn = Callable[[ReadOnlyGraph], Awaitable[Preview]]
type PermissionWarningFn = Callable[[str], tuple[str, dict[str, str]] | None]
type ExecuteFn = Callable[[GraphWriter], Awaitable[str]]

DRY_RUN_WARNING_KEYS: Final[dict[str, str]] = {
    "perm.warn_missing": "write.dry_run_perm_missing",
    "perm.warn_unknown": "write.dry_run_perm_unknown",
}
KEY_MISMATCH: Final = "write.key_mismatch"
OUTCOME_UNKNOWN: Final = "write.outcome_unknown"
AUDIT_UNAVAILABLE: Final = "write.audit_unavailable"
APPROVAL_EXEMPT_NOT_LOCAL: Final = "write.approval_exempt_not_local"
CAP_REACHED: Final = "write.cap_reached"
META_HALT_COOLING: Final = "write.blocked_meta_halt"
META_HALT_OVER: Final = "write.blocked_meta_halt_over"
TOKEN_REJECTION_KEYS: Final[dict[str, str]] = {
    "expired": "write.token_expired",
    "used": "write.token_used",
    "changed": "write.token_changed",
    "unknown": "write.token_unknown",
}


_OWN_PAYLOAD_ORIGINS: Final = ("autoreply", "autoreply_ai")
_TEXT_SHA_LENGTH: Final = 16


def audit_payload(req: WriteRequest) -> dict[str, object]:
    """The business arguments as logged. Replies sent by the autopilot keep ids, a length and a hash
    only: the text is derived from third-party comments, so it never enters the audit log."""
    args = dict(req.args)
    if req.origin not in _OWN_PAYLOAD_ORIGINS:
        return args
    text = args.pop("text", None)
    if isinstance(text, str):
        args["text_len"] = len(text)
        args["text_sha"] = hashlib.sha256(text.encode("utf-8")).hexdigest()[:_TEXT_SHA_LENGTH]
    return args


class WriteGuard:
    def __init__(
        self,
        settings: Settings,
        audit: AuditLog,
        pending: PendingStore,
        idem: IdempotencyStore,
        clock: WallClock,
        reader_factory: Callable[[], ReadOnlyGraph],
        writer_factory: Callable[[], GraphWriter],
        *,
        db: sqlite3.Connection,
        pacer: WritePacer | None = None,
        taint: TaintClock | None = None,
        permission_warning: PermissionWarningFn | None = None,
        halt_store: ScheduleStore | None = None,
    ) -> None:
        self._settings = settings
        self._audit = audit
        self._pending = pending
        self._idem = idem
        self._clock = clock
        self._reader_factory = reader_factory
        self._writer_factory = writer_factory
        self._db = db
        self._pacer = pacer
        self._taint = taint
        self._permission_warning = permission_warning
        self._halt_store = halt_store
        self._caps = CapPolicy.from_settings(settings)

    def _after_untrusted_read(self) -> bool:
        if self._taint is None:
            return False
        return self._taint.recent(self._clock.now(), self._settings.taint_window_seconds)

    def _note_preview(self, shown: Preview) -> None:
        if shown.carries_untrusted and self._taint is not None:
            self._taint.mark_untrusted_read(self._clock.now())

    def _record(
        self,
        req: WriteRequest,
        event: AuditEvent,
        payload_hash: str,
        *,
        idempotency_key: str | None,
        result_id: str | None = None,
        error_kind: str | None = None,
    ) -> None:
        self._audit.append(
            AuditEntry(
                tool=req.tool,
                capability=req.capability,
                event=event,
                mode=self._settings.approval_mode,
                payload_hash=payload_hash,
                idempotency_key=idempotency_key,
                result_id=result_id,
                payload=audit_payload(req),
                error_kind=error_kind,
                after_untrusted_read=self._after_untrusted_read() or req.inherited_untrusted,
                origin=req.origin,
                remote=not req.local,
            )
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
        require_capability(self._settings, req.capability)
        if not req.needs_approval and not req.local:
            raise SafetyProblem(APPROVAL_EXEMPT_NOT_LOCAL)  # only a local change may skip approval
        payload_hash = canonical_hash(req.tool, dict(req.args))
        if dry_run:
            shown = await preview(self._reader_factory())
            self._note_preview(shown)
            self._record(req, "dry_run", payload_hash, idempotency_key=idempotency_key)
            warning = None if self._permission_warning is None else self._permission_warning(req.tool)
            return WriteOutcome(
                status="dry_run",
                preview=shown,
                message_key="write.dry_run" if warning is None else DRY_RUN_WARNING_KEYS[warning[0]],
                message_fields={} if warning is None else dict(warning[1]),
            )
        if idempotency_key is not None:
            prior = self._idempotent(req, payload_hash, idempotency_key)
            if prior is not None:
                return prior
        return await self._approve_and_execute(
            req, payload_hash, preview, execute, confirm_token, idempotency_key
        )

    def _idempotent(self, req: WriteRequest, payload_hash: str, key: str) -> WriteOutcome | None:
        state, result_id, mismatch = self._idem.lookup(key, req.tool, payload_hash)
        if mismatch:
            self._reject(req, payload_hash, key, "key_mismatch")
            raise SafetyProblem(KEY_MISMATCH)
        if state == "done":
            return WriteOutcome(
                status="duplicate", result_id=result_id, message_key="write.duplicate", message_fields={}
            )
        if state in ("in_flight", "unknown"):
            return WriteOutcome(status="duplicate", message_key=OUTCOME_UNKNOWN, message_fields={})
        return None  # new, or failed earlier (a failed write definitely did not happen)

    def _reject(self, req: WriteRequest, payload_hash: str, key: str | None, error_kind: str) -> None:
        try:
            self._record(req, "rejected", payload_hash, idempotency_key=key, error_kind=error_kind)
        except AuditWriteError:
            pass  # a rejection changes nothing, so an unwritable log must not hide the reason

    async def _approve_and_execute(
        self,
        req: WriteRequest,
        payload_hash: str,
        preview: PreviewFn,
        execute: ExecuteFn,
        confirm_token: str | None,
        idempotency_key: str | None,
    ) -> WriteOutcome:
        # A scheduled replay was approved when it was queued; a rule reply was approved when the person
        # wrote the rule and consented; a local cancel only reduces posting.
        skip_approval = (
            req.origin in ("scheduled", "autoreply")
            or (req.origin == "autoreply_ai" and req.ai_send_mode)
            or not req.needs_approval
        )
        confirm = self._settings.approval_mode == "confirm" and not skip_approval
        if confirm and confirm_token is None:
            return await self._queue_for_approval(req, payload_hash, preview, idempotency_key)
        if not req.local:  # local queue changes never touch Meta, so caps and pacing do not apply
            self._check_caps_and_pacing(req, payload_hash, idempotency_key)  # before a token is spent
        if confirm and confirm_token is not None:
            self._consume(req, payload_hash, confirm_token, idempotency_key)
        return await self._execute_once(req, payload_hash, execute, idempotency_key)

    async def _queue_for_approval(
        self, req: WriteRequest, payload_hash: str, preview: PreviewFn, idempotency_key: str | None
    ) -> WriteOutcome:
        shown = await preview(self._reader_factory())
        self._note_preview(shown)
        row = self._pending.record(req.tool, payload_hash, dict(req.args))
        self._reject(req, payload_hash, idempotency_key, "approval_required")
        return WriteOutcome(
            status="approval_required",
            pending_id=row.id,
            preview=shown,
            message_key="write.approval_required",
            message_fields={"pending_id": row.id},
        )

    def _check_caps_and_pacing(self, req: WriteRequest, payload_hash: str, key: str | None) -> None:
        verdict = check_caps(self._audit, self._caps, self._clock.now())
        if not verdict.allowed:
            self._reject(req, payload_hash, key, f"cap_{verdict.reason}")
            raise SafetyProblem(CAP_REACHED, minutes=verdict.retry_after_minutes)
        if self._pacer is not None:
            try:
                self._pacer.check()
            except WriteBlocked as blocked:
                self._reject(req, payload_hash, key, blocked.key.removeprefix("write."))
                raise
        self._refuse_if_halted(req, payload_hash, key)

    def _refuse_if_halted(self, req: WriteRequest, payload_hash: str, key: str | None) -> None:
        """Circuit breaker: after a block-style answer from Meta nothing is sent until the person resumes."""
        if self._halt_store is None:
            return
        info = meta_halt.active(self._halt_store)
        if info is None:
            return
        hours = info.hours_left(self._halt_store.now())
        self._reject(req, payload_hash, key, "meta_halt")
        if hours > 0:
            raise SafetyProblem(META_HALT_COOLING, hours=hours)
        raise SafetyProblem(META_HALT_OVER)

    def _trip_if_blocked(self, exc: BaseException) -> None:
        """Remember a block-style answer from Meta so every writer stops (the write's own result is kept)."""
        store = self._halt_store
        if store is None:
            return
        hours = self._settings.meta_block_cooldown_hours
        try:
            reason = block_reason(exc)
            if reason is not None:
                meta_halt.trip(store, reason, store.now(), hours)
            elif is_token_rejection(exc):
                meta_halt.note_token_rejection(store, store.now(), hours)
        except sqlite3.Error:
            pass  # the failure itself is reported; an unsaved halt is saved on the next block

    def _consume(self, req: WriteRequest, payload_hash: str, token: str, idempotency_key: str | None) -> None:
        verdict = consume(self._db, self._clock, token, req.tool, payload_hash)
        if verdict != "accepted":
            self._reject(req, payload_hash, idempotency_key, f"token_{verdict}")
            raise SafetyProblem(TOKEN_REJECTION_KEYS[verdict])

    async def _execute_once(
        self, req: WriteRequest, payload_hash: str, execute: ExecuteFn, idempotency_key: str | None
    ) -> WriteOutcome:
        if idempotency_key is not None and not self._idem.begin(idempotency_key, req.tool, payload_hash):
            return WriteOutcome(status="duplicate", message_key=OUTCOME_UNKNOWN, message_fields={})
        try:
            if self._pacer is not None and not req.local:
                await self._pacer.acquire()
            self._record(req, "started", payload_hash, idempotency_key=idempotency_key)
        except (AuditWriteError, WriteBlocked) as exc:
            self._finish_key(idempotency_key, "failed", None)  # nothing was sent: the key stays usable
            if isinstance(exc, AuditWriteError):
                raise SafetyProblem(AUDIT_UNAVAILABLE) from exc  # fail closed: no audit, no write
            raise
        try:
            result_id = await execute(self._writer_factory())
        except Exception as exc:
            if self._pacer is not None:
                self._pacer.record_failure(exc)
            self._trip_if_blocked(exc)
            outcome = classify_outcome(exc)
            self._finish_key(idempotency_key, outcome.status, None)
            self._terminal(req, outcome.status, payload_hash, idempotency_key, None, outcome.error_kind)
            if outcome.status == "failed":
                raise  # a definite answer (API error or refused before sending): nothing was posted
            raise SafetyProblem(OUTCOME_UNKNOWN) from exc
        self._finish_key(idempotency_key, "done", result_id)
        self._terminal(req, "done", payload_hash, idempotency_key, result_id, None)
        return WriteOutcome(status="done", result_id=result_id, message_key="write.done", message_fields={})

    def _finish_key(self, key: str | None, state: FinishState, result_id: str | None) -> None:
        if key is not None:
            self._idem.finish(key, state, result_id)

    def _terminal(
        self,
        req: WriteRequest,
        event: AuditEvent,
        payload_hash: str,
        key: str | None,
        result_id: str | None,
        error_kind: str | None,
    ) -> None:
        # The write already happened (or failed): a log error here must not hide its result.
        with contextlib.suppress(AuditWriteError):
            self._record(
                req, event, payload_hash, idempotency_key=key, result_id=result_id, error_kind=error_kind
            )


__all__ = ["ExecuteFn", "PreviewFn", "WriteGuard"]
