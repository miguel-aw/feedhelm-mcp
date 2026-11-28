"""Append-only local audit log of every write: JSON lines, redacted, private, rotated.

Callers fail closed: when `append` raises AuditWriteError the write must not proceed (the guard
in a later plan enforces it). Interpretation of started/done pairs lives elsewhere; this
module only stores and reads entries and counts events for the caps.
"""

import contextlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.payload import redact_payload

# "observed" is a local, non-write decision record (comment autopilot poll, skip, match, wait):
# it never reached Meta, so it is always remote=false and carries only ids, codes and counts.
type AuditEvent = Literal["dry_run", "started", "done", "failed", "unknown", "rejected", "observed"]

OBSERVED_PAYLOAD_KEYS: Final = frozenset(
    {"comment_id", "media_id", "reason", "rule_id", "rules_sha", "text_len", "text_sha", "n", "person"}
)
OBSERVED_VALUE_MAX: Final = 64

_FILE_MODE: Final = 0o600
AUDIT_FILE_NAME: Final = "audit-log.jsonl"  # not "audit.jsonl": that would look like a message key


class AuditWriteError(Exception):
    """The audit entry could not be stored; the write it describes must not run."""


def observed_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep only allowlisted keys with short scalar values: no comment text can enter an observed line."""
    kept: dict[str, Any] = {}
    for key, value in payload.items():
        if key not in OBSERVED_PAYLOAD_KEYS:
            continue
        if isinstance(value, bool | int):
            kept[key] = value
        elif isinstance(value, str):
            kept[key] = value[:OBSERVED_VALUE_MAX]
    return kept


class AuditEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    v: int = 1
    ts: str = ""
    tool: str
    capability: str
    event: AuditEvent
    mode: str
    payload_hash: str
    idempotency_key: str | None = None
    result_id: str | None = None
    payload: dict[str, Any] = {}
    after_untrusted_read: bool = False
    error_kind: str | None = None
    # Where the write came from, and whether it reached Meta. Older lines lack both and read as
    # interactive and remote.
    origin: str = "interactive"
    remote: bool = True


class AuditLog:
    def __init__(
        self, path: Path, *, max_bytes: int, keep_files: int, redactor: Redactor, clock: WallClock
    ) -> None:
        self.path = path
        self._max_bytes = max_bytes
        self._keep = keep_files
        self._redactor = redactor
        self._clock = clock

    def _rotated(self, index: int) -> Path:
        return self.path.with_name(f"{self.path.name}.{index}")

    def _rotate_if_needed(self) -> None:
        if not self.path.exists() or self.path.stat().st_size < self._max_bytes:
            return
        self._rotated(self._keep).unlink(missing_ok=True)
        for index in range(self._keep - 1, 0, -1):
            if self._rotated(index).exists():
                self._rotated(index).replace(self._rotated(index + 1))
        self.path.replace(self._rotated(1))

    def append(self, entry: AuditEntry) -> None:
        if entry.event == "observed":
            entry = entry.model_copy(update={"remote": False, "payload": observed_payload(entry.payload)})
        stamped = entry.model_copy(
            update={
                "ts": self._clock.now().isoformat(),
                "payload": redact_payload(entry.payload, self._redactor),
            }
        )
        line = self._redactor.scrub(stamped.model_dump_json()) + "\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._rotate_if_needed()
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, _FILE_MODE)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
            if sys.platform != "win32":
                with contextlib.suppress(OSError):
                    self.path.chmod(_FILE_MODE)
        except (OSError, ValueError) as exc:
            raise AuditWriteError("audit entry could not be written") from exc

    def _files_newest_first(self) -> list[Path]:
        return [p for p in (self.path, *(self._rotated(i) for i in range(1, self._keep + 1))) if p.is_file()]

    def _iter_newest_first(self) -> list[AuditEntry]:
        entries: list[AuditEntry] = []
        for file in self._files_newest_first():
            try:
                lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for raw in reversed(lines):
                with contextlib.suppress(ValidationError, ValueError):
                    entries.append(AuditEntry.model_validate(json.loads(raw)))
        return entries

    def read_recent(self, limit: int, tool: str | None = None, since: str | None = None) -> list[AuditEntry]:
        floor = datetime.fromisoformat(since) if since else None
        out: list[AuditEntry] = []
        for entry in self._iter_newest_first():
            if tool is not None and entry.tool != tool:
                continue
            if floor is not None and datetime.fromisoformat(entry.ts) < floor:
                continue
            out.append(entry)
            if len(out) >= limit:
                break
        return out

    def count_events(self, event: str, since: datetime) -> int:
        return sum(
            1
            for entry in self._iter_newest_first()
            if entry.event == event and datetime.fromisoformat(entry.ts) >= since
        )

    def event_times(self, event: str, since: datetime, *, remote_only: bool = False) -> list[datetime]:
        """Timestamps of `event` entries at or after `since`, oldest first.

        `remote_only` skips entries that never reached Meta (local queue changes)."""
        times = [
            datetime.fromisoformat(entry.ts)
            for entry in self._iter_newest_first()
            if entry.event == event
            and datetime.fromisoformat(entry.ts) >= since
            and (entry.remote or not remote_only)
        ]
        return sorted(times)
