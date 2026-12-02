"""Cursor pagination helpers: only the opaque `after` cursor is ever surfaced, never a Meta URL."""

import re
from collections.abc import Mapping
from typing import Any, Final

# Unverified: cursor charset is conservative (confirm live with one 2-page list).
CURSOR_PATTERN: Final = re.compile(r"^[A-Za-z0-9_=-]{1,2048}\Z")


def valid_cursor(value: str) -> bool:
    return CURSOR_PATTERN.match(value) is not None


def next_cursor(body: Mapping[str, Any]) -> str | None:
    """Return paging.cursors.after only when Meta says a next page exists (paging.next present)."""
    paging = body.get("paging")
    if not isinstance(paging, Mapping) or not paging.get("next"):
        return None
    cursors = paging.get("cursors")
    if not isinstance(cursors, Mapping):
        return None
    after = cursors.get("after")
    if isinstance(after, str) and valid_cursor(after):
        return after
    return None


def after_cursor(body: Mapping[str, Any]) -> str | None:
    """paging.cursors.after for edges that send cursors but no `next` link (Meta's tags, mentions and
    business discovery pages say so). Without `next` the last page cannot be told apart, so the
    final call may return an empty page."""
    paging = body.get("paging")
    cursors = paging.get("cursors") if isinstance(paging, Mapping) else None
    after = cursors.get("after") if isinstance(cursors, Mapping) else None
    return after if isinstance(after, str) and valid_cursor(after) else None
