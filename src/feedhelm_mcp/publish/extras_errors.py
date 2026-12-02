"""Turn Meta's refusal of an optional publish setting into a plain, specific catalog key. Pure.

Meta's own message text never reaches the assistant or the person (the error layer carries catalog keys
only). Here the message is only MATCHED against the reasons Meta's reference documents (the location
error and the four partnership label errors); the text shown is ours, in English or Portuguese. When the
reason is not recognised but the request carried optional settings, the answer names the group of
settings instead of a bare "invalid request".
"""

from collections.abc import Mapping
from typing import Final

from feedhelm_mcp.graph.errors import ErrorKind, GraphError

EXTRA_PARAMS: Final = frozenset(
    {
        "user_tags",
        "location_id",
        "collaborators",
        "cover_url",
        "trial_params",
        "is_paid_partnership",
        "branded_content_sponsor_ids",
    }
)
KEY_EXTRAS_REJECTED: Final = "fix.publish_extras_rejected"

# (lower-case fragment of Meta's documented reason, catalog key). Source: Meta's content publishing guide
# (partnership label errors) and the media reference (location error), read 2026-12-02.
_KNOWN_REASONS: Final[tuple[tuple[str, str], ...]] = (
    ("invalid_location_id", "fix.publish_location_invalid"),
    ("not eligible for branded content", "fix.publish_partnership_not_eligible"),
    ("sponsor cannot be tagged", "fix.publish_partnership_sponsor"),
    ("maximum number of sponsors", "fix.publish_partnership_too_many"),
    ("tag yourself as sponsor", "fix.publish_partnership_self"),
)


def rejection_key(error: GraphError, sent: Mapping[str, object]) -> str | None:
    """The more specific catalog key, or None to keep the error's own."""
    if not EXTRA_PARAMS & set(sent):
        return None
    message = error.meta_message.lower()
    for fragment, key in _KNOWN_REASONS:
        if fragment in message:
            return key
    return KEY_EXTRAS_REJECTED if error.kind is ErrorKind.INVALID_REQUEST else None


def reworded(error: GraphError, key: str) -> GraphError:
    """The same error (codes, trace id) with a more specific hint."""
    return GraphError(
        kind=error.kind,
        hint_key=key,
        code=error.code,
        subcode=error.subcode,
        http_status=error.http_status,
        trace_id=error.trace_id,
        retry_after_minutes=error.retry_after_minutes,
        meta_message=error.meta_message,
        local=error.local,
    )
