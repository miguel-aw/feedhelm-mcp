"""Find out what Meta did with an unknown publish, from reads only.

Meta's own state decides: the container must read PUBLISHED, and exactly one very recent media
item must exist. Zero or several candidates mean "cannot tell": the person checks the app. This
module never guesses and never writes.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final

from feedhelm_mcp.publish.jobs import JobRecord
from feedhelm_mcp.services.media import get_container_status
from feedhelm_mcp.services.rawfields import timestamp_field
from feedhelm_mcp.services.reader import GraphReader

RECONCILE_SKEW_SECONDS: Final = 120
RECENT_LIMIT: Final = 5
RECENT_FIELDS: Final = "id,timestamp"


def _stamp(row: Mapping[str, Any]) -> float | None:
    parsed: datetime | None = timestamp_field(row)
    return None if parsed is None else parsed.timestamp()


def pick_candidate(rows: Sequence[object], sent_at: float, skew_seconds: float) -> str | None:
    """Pure: the single row at or after `sent_at - skew`, or None when there are none or several."""
    found: list[str] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        stamp = _stamp(row)
        media_id = row.get("id")
        if stamp is not None and isinstance(media_id, str) and stamp >= sent_at - skew_seconds:
            found.append(media_id)
    return found[0] if len(found) == 1 else None


async def reconcile(
    reader: GraphReader, job: JobRecord, ig_user_id: str, skew_seconds: float = RECONCILE_SKEW_SECONDS
) -> str | None:
    if job.container_id is None:
        return None
    status = await get_container_status(reader, job.container_id, ig_user_id)
    if status.status_code != "PUBLISHED":
        return None
    response = await reader.get(
        ig_user_id, "media", params={"fields": RECENT_FIELDS, "limit": RECENT_LIMIT}, account_key=ig_user_id
    )
    since = job.publish_sent_at if job.publish_sent_at is not None else job.created_at
    rows = response.data.get("data")
    return pick_candidate(rows if isinstance(rows, list) else [], since, skew_seconds)
