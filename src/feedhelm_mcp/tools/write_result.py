"""The shared result shape of the plain write tools and its localization."""

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.safety.models import Preview, WriteOutcome


class WriteResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    message: str
    pending_id: str | None = None
    result_id: str | None = None
    preview: Preview | None = None


def to_write_result(outcome: WriteOutcome, lang: Lang) -> WriteResult:
    """Localize a guard outcome. The message is a catalog text; remote text only sits in preview."""
    return WriteResult(
        status=outcome.status,
        message=t(outcome.message_key, lang, **outcome.message_fields),
        pending_id=outcome.pending_id,
        result_id=outcome.result_id,
        preview=outcome.preview,
    )
