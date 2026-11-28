"""Typed readers for loosely shaped Graph response dicts: wrong types yield None, never raise."""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

_TIMESTAMP_FORMAT: Final = "%Y-%m-%dT%H:%M:%S%z"


def text_field(raw: Mapping[str, Any], key: str) -> str | None:
    value = raw.get(key)
    return value if isinstance(value, str) else None


def int_field(raw: Mapping[str, Any], key: str) -> int | None:
    value = raw.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def flag_field(raw: Mapping[str, Any], key: str) -> bool | None:
    value = raw.get(key)
    return value if isinstance(value, bool) else None


def timestamp_field(raw: Mapping[str, Any], key: str = "timestamp") -> datetime | None:
    value = raw.get(key)
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.strptime(value, _TIMESTAMP_FORMAT)
    except ValueError:
        return None
    return parsed


def time_field(raw: Mapping[str, Any], key: str) -> datetime | None:
    """An ISO text with offset, or a UNIX number (UTC); anything else is None."""
    value = raw.get(key)
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        try:
            return datetime.fromtimestamp(value, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    return timestamp_field(raw, key)
