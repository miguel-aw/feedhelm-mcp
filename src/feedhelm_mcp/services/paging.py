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
