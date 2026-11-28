"""Pure time rules: the person's "when" becomes one UTC instant, or a plain problem key.

No clock reads and no file reads: the caller passes `now`, the zone and the bounds. Problem
results are message keys (the shells render the text). Weekday and month names are NOT taken
from the process locale; callers look them up with the `sched.weekday.N` and `sched.month.N` keys.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_PATTERN: Final = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})?")
_ZONE_MARK: Final = "zoneinfo/"


@dataclass(frozen=True)
class ParsedWhen:
    utc: datetime
    ambiguous: bool


@dataclass(frozen=True)
class LocalParts:
    weekday: int
    day: int
    month: int
    year: int
    hour: str
    minute: str
    zone: str


def _read(text: str) -> datetime | None:
    if _PATTERN.fullmatch(text) is None:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _local_to_utc(naive: datetime, zone: ZoneInfo) -> ParsedWhen | str:
    first = naive.replace(tzinfo=zone, fold=0)
    as_utc = first.astimezone(UTC)
    if as_utc.astimezone(zone).replace(tzinfo=None) != naive:
        return "sched.time_does_not_exist"
    second = naive.replace(tzinfo=zone, fold=1)
    return ParsedWhen(as_utc, first.utcoffset() != second.utcoffset())


def parse_when(
    text: str, *, zone: ZoneInfo | None, now: datetime, min_lead_s: int, max_days: int
) -> ParsedWhen | str:
    parsed = _read(text.strip())
    if parsed is None:
        return "sched.time_bad_format"
    if parsed.tzinfo is not None:
        result: ParsedWhen | str = ParsedWhen(parsed.astimezone(UTC), False)
    elif zone is None:
        return "sched.timezone_needed"
    else:
        result = _local_to_utc(parsed, zone)
    if isinstance(result, str):
        return result
    if result.utc < now + timedelta(seconds=min_lead_s):
        return "sched.time_too_soon"
    if result.utc > now + timedelta(days=max_days):
        return "sched.time_too_far"
    return result


def local_parts(utc: datetime, zone: ZoneInfo) -> LocalParts:
    local = utc.astimezone(zone)
    return LocalParts(
        weekday=local.weekday(),
        day=local.day,
        month=local.month,
        year=local.year,
        hour=f"{local.hour:02d}",
        minute=f"{local.minute:02d}",
        zone=zone.key,
    )


def is_known_zone(name: str) -> bool:
    """True when `name` is a time zone the system knows (for example Europe/Lisbon)."""
    if not name:
        return False
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True


def zone_from_localtime_target(target: str) -> str | None:
    """Zone name from a resolved localtime link target such as .../zoneinfo/Europe/Lisbon."""
    index = target.rfind(_ZONE_MARK)
    if index < 0:
        return None
    name = target[index + len(_ZONE_MARK) :]
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None
    return name
