"""One place that writes an `observed` audit line for the autopilot.

An observed line records a local decision (a skip, a gate, a resolve) with ids, codes, lengths and
hashes only: the audit log itself drops every other key (see `observed_payload`), so no comment
text or username can enter a line even by a caller mistake. Best effort: an unwritable log never
stops a decision, because real writes fail closed on their own audit entry.
"""

import contextlib
from typing import Any, Final

from feedhelm_mcp.safety.audit import AuditEntry, AuditLog, AuditWriteError
from feedhelm_mcp.safety.payload import canonical_hash

_PREFIX: Final = "autoreply"
# The audit origin of an observed line (a record, not a write request: it never reaches the guard).
AUDIT_ORIGIN: Final = _PREFIX
AUDIT_ORIGIN_AI: Final = f"{_PREFIX}_ai"  # observed lines of Tier 3 decisions
TOOL_SKIP: Final = f"{_PREFIX}.skip"
TOOL_GATE: Final = f"{_PREFIX}.gate"
TOOL_RESOLVE: Final = f"{_PREFIX}.resolve"
TOOL_POLL: Final = f"{_PREFIX}.poll"
TOOL_MATCH: Final = f"{_PREFIX}.match"
TOOL_WAIT: Final = f"{_PREFIX}.wait"
TOOL_AI_DRAFT: Final = f"{_PREFIX}.ai_draft"
TOOL_AI_SKIP: Final = f"{_PREFIX}.ai_skip"
TOOL_AI_SEND: Final = f"{_PREFIX}.ai_send"
_OBSERVED_MODE: Final = "auto"


def observe(audit: AuditLog, tool: str, payload: dict[str, Any], *, origin: str = AUDIT_ORIGIN) -> None:
    with contextlib.suppress(AuditWriteError):
        audit.append(
            AuditEntry(
                tool=tool,
                capability="comments",
                event="observed",
                mode=_OBSERVED_MODE,
                payload_hash=canonical_hash(tool, payload),
                payload=payload,
                origin=origin,
                after_untrusted_read=True,
            )
        )


MAX_DECISION_LINES: Final = 200


class LineBudget:
    """At most MAX_DECISION_LINES decision lines per pass; the rest become one overflow count."""

    def __init__(self, audit: AuditLog, limit: int = MAX_DECISION_LINES) -> None:
        self._audit = audit
        self._limit = limit
        self._used = 0
        self._dropped = 0

    def emit(self, tool: str, payload: dict[str, Any]) -> None:
        if self._used < self._limit:
            self._used += 1
            observe(self._audit, tool, payload)
        else:
            self._dropped += 1

    def close(self, tool: str) -> None:
        if self._dropped:
            observe(self._audit, tool, {"reason": "overflow", "n": self._dropped})
            self._dropped = 0
