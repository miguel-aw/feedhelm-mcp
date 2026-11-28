"""Parse Meta usage headers into a small snapshot. Pure: stdlib only, never raises."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

APP_USAGE_HEADER: Final = "x-app-usage"
BUC_USAGE_HEADER: Final = "x-business-use-case-usage"

_PCT_KEYS: Final = ("call_count", "total_time", "total_cputime")


@dataclass(frozen=True)
class UsageSnapshot:
    app_call_pct: int | None
    app_time_pct: int | None
    app_cputime_pct: int | None
    buc_max_pct: int | None
    regain_access_minutes: int | None

    @property
    def max_pct(self) -> int | None:
        values = [
            v
            for v in (
                self.app_call_pct,
                self.app_time_pct,
                self.app_cputime_pct,
                self.buc_max_pct,
            )
            if v is not None
        ]
        return max(values) if values else None


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value)


def _header(headers: Mapping[str, str], name: str) -> object | None:
    for key, raw in headers.items():
        if key.lower() == name:
            try:
                parsed: object = json.loads(raw)
            except (ValueError, TypeError):
                return None
            return parsed
    return None


def _parse_app(data: object) -> tuple[int | None, int | None, int | None] | None:
    if not isinstance(data, dict):
        return None
    values = tuple(_as_int(data.get(k)) for k in _PCT_KEYS)
    if all(v is None for v in values):
        return None
    return values[0], values[1], values[2]


def _parse_buc(data: object) -> tuple[int | None, int | None] | None:
    if not isinstance(data, dict):
        return None
    pcts: list[int] = []
    regain: list[int] = []
    for entries in data.values():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            pcts.extend(v for k in _PCT_KEYS if (v := _as_int(entry.get(k))) is not None)
            wait = _as_int(entry.get("estimated_time_to_regain_access"))
            if wait:
                regain.append(wait)
    if not pcts and not regain:
        return None
    return (max(pcts) if pcts else None, max(regain) if regain else None)


def parse_usage(headers: Mapping[str, str]) -> UsageSnapshot | None:
    """Return a snapshot from the usage headers, or None when absent or unusable."""
    app = _parse_app(_header(headers, APP_USAGE_HEADER))
    buc = _parse_buc(_header(headers, BUC_USAGE_HEADER))
    if app is None and buc is None:
        return None
    call, time_pct, cpu = app if app is not None else (None, None, None)
    buc_max, regain = buc if buc is not None else (None, None)
    return UsageSnapshot(call, time_pct, cpu, buc_max, regain)
