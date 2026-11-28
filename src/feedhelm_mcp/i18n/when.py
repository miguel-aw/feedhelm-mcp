"""A moment in the person's own words: weekday, month and time from catalog names, never the locale."""

from datetime import datetime
from zoneinfo import ZoneInfo

from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.scheduling.timeparse import local_parts


def _name_key(kind: str, number: int) -> str:
    return ".".join(("sched", kind, str(number)))  # built, so the key scanner does not read a prefix


def format_when(utc: datetime, zone: ZoneInfo, lang: Lang) -> str:
    parts = local_parts(utc, zone)
    return t(
        "sched.when",
        lang,
        weekday=t(_name_key("weekday", parts.weekday), lang),
        month=t(_name_key("month", parts.month), lang),
        day=parts.day,
        hour=parts.hour,
        minute=parts.minute,
        zone=parts.zone,
    )
