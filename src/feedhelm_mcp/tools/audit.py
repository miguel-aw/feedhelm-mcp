"""list_audit_log: read-only view of the local audit trail. Stored payload text is model-written."""

import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.graph.untrusted import UntrustedText, untrusted
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME, AuditLog
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec

AUDIT_LIMIT_DEFAULT = 20
AUDIT_LIMIT_MAX = 100
PAYLOAD_MAX_CHARS = 2000

AUDIT_DESCRIPTION = describe(
    "Lists the most recent changes this server recorded in its local audit log (what, when, which "
    "tool and the resulting id), newest first, up to 100. Never shows tokens. The recorded payload "
    "text was written earlier through write tools.",
    untrusted=True,
)

AuditLimit = Annotated[int, Field(ge=1, le=AUDIT_LIMIT_MAX, description="Entries to return")]


class AuditEntryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ts: str
    tool: str
    capability: str
    event: str
    mode: str
    result_id: str | None
    error_kind: str | None
    after_untrusted_read: bool
    origin: str
    remote: bool
    payload: UntrustedText | None


class AuditListResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[AuditEntryView]
    summary: str


def audit_log_for(rt: ReadRuntime) -> AuditLog:
    settings = rt.settings
    return AuditLog(
        state_dir() / AUDIT_FILE_NAME,
        max_bytes=settings.audit_max_bytes,
        keep_files=settings.audit_keep_files,
        redactor=rt.redactor,
        clock=rt,
    )


def audit_specs(rt: ReadRuntime) -> list[ToolSpec]:
    async def list_audit_log(
        limit: AuditLimit = AUDIT_LIMIT_DEFAULT, tool: str | None = None, since: str | None = None
    ) -> AuditListResult:
        entries = audit_log_for(rt).read_recent(limit, tool=tool, since=since)
        views = [
            AuditEntryView(
                ts=e.ts,
                tool=e.tool,
                capability=e.capability,
                event=e.event,
                mode=e.mode,
                result_id=e.result_id,
                error_kind=e.error_kind,
                after_untrusted_read=e.after_untrusted_read,
                origin=e.origin,
                remote=e.remote,
                payload=untrusted(
                    "write_payload",
                    json.dumps(e.payload, ensure_ascii=False, sort_keys=True),
                    PAYLOAD_MAX_CHARS,
                ),
            )
            for e in entries
        ]
        key = "audit.summary" if views else "audit.empty"
        return AuditListResult(entries=views, summary=t(key, rt.lang, count=len(views)))

    return [
        ToolSpec(
            name="list_audit_log",
            title=title("Audit log"),
            description=AUDIT_DESCRIPTION,
            fn=list_audit_log,
            open_world=False,
            untrusted_output=True,
        )
    ]
