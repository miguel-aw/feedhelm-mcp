"""Plain data the guard exchanges with write tools. Remote text appears only inside Preview.fields,
which tool code must build from UntrustedText; every message here is a catalog key plus fields."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from feedhelm_mcp.config.capabilities import WriteCapability


@dataclass(frozen=True)
class WriteRequest:
    """One intended write: the tool name, its capability and its business arguments only
    (no dry_run, confirm_token or idempotency_key; those are separate guard parameters)."""

    tool: str
    capability: WriteCapability
    args: Mapping[str, Any]
    # "scheduled" is only ever set by scheduling/guard_port.py (AST-tested): the runner replays a write
    # the person approved earlier, so confirm mode does not ask again at run time.
    # "autoreply" is only ever set by autoreply/guard_port.py (AST-tested): a reply from a rule the person
    # wrote and consented to. "autoreply_ai" (optional AI drafts) never skips approval.
    origin: Literal["interactive", "scheduled", "autoreply", "autoreply_ai"] = "interactive"
    # The schedule-time taint: the runner's own taint clock is empty, so the stored value is carried here.
    inherited_untrusted: bool = False
    # True when the write only changes this computer's queue and never calls Meta (no caps, no pacing).
    local: bool = False
    # False is only for cancelling a scheduled post (it only reduces posting); the guard refuses it
    # unless `local` is also true.
    needs_approval: bool = True
    # True only when set by autoreply/ai/guard_port.py for a reply the person allowed to be posted without
    # review (the second typed phrase of enable-ai). Draft mode has no send path, so it never sets it.
    ai_send_mode: bool = False


class Preview(BaseModel):
    model_config = ConfigDict(frozen=True)

    summary_key: str
    fields: dict[str, Any] = Field(default_factory=dict)
    would_change: bool = True
    # True when `fields` hold UntrustedText (text written by other people): the guard marks taint.
    carries_untrusted: bool = False


class WriteOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["done", "dry_run", "approval_required", "duplicate"]
    pending_id: str | None = None
    result_id: str | None = None
    preview: Preview | None = None
    message_key: str
    message_fields: dict[str, Any] = Field(default_factory=dict)
