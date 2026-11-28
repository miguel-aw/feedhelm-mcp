"""What the inbox tools return: ids, states and catalog sentences; stranger text only as UntrustedText."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from feedhelm_mcp.graph.untrusted import UntrustedText
from feedhelm_mcp.safety.models import Preview


class InboxItem(BaseModel):
    """One collected comment. `username`, `text` and `draft` are written by other people (or by a model
    that read them), so they are the only fields that can hold such text and all of them are marked."""

    model_config = ConfigDict(extra="forbid")

    comment_id: str
    media_id: str
    state: str
    reason: str | None = None
    commented_at: str
    username: UntrustedText | None = None
    text: UntrustedText | None = None
    draft: UntrustedText | None = None
    needs_human: bool = False  # a built-in safety screen says only a person may answer this one
    person: str | None = None  # the hashed commenter key (never the name), for the allow and deny lists


class InboxListResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["on", "off"]
    message: str
    digest: str = ""
    reply_policy: str = ""
    items: list[InboxItem] = Field(default_factory=list)
    next_cursor: str | None = None


class HandledResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["handled", "unchanged", "dry_run", "off"]
    message: str
    comment_id: str | None = None
    preview: Preview | None = None
