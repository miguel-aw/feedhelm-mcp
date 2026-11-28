"""Pure writer for the few non-secret settings that guided setup persists in config.toml.

Flat top-level lines only. The person's comments and other lines are kept; an existing
owned key is replaced in place and missing ones are appended. A file with tables, inline
tables or multi-line values for an owned key is never rewritten: the exact lines to add
are returned instead. Keys outside OWNED_KEYS (every secret included) raise ValueError.
"""

import json
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from feedhelm_mcp.scheduling.timeparse import is_known_zone

OWNED_KEYS: Final = ("language", "approval_mode", "write_capabilities", "app_id", "ig_user_id", "timezone")
_ID_KEYS: Final = ("app_id", "ig_user_id")
_DIGITS = re.compile(r"[0-9]{1,32}")

type Value = str | Sequence[str]


class TomlOutcome(StrEnum):
    WRITTEN = "written"
    UNCHANGED = "unchanged"
    NEEDS_MANUAL = "needs_manual"
    INVALID_TOML = "invalid_toml"


@dataclass(frozen=True)
class TomlMerge:
    text: str
    outcome: TomlOutcome
    lines_to_add: list[str] = field(default_factory=list)


def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def render_value(value: Value) -> str:
    if isinstance(value, str):
        return _quote(value)
    return "[" + ", ".join(_quote(item) for item in value) + "]"


def _validate(updates: Mapping[str, Value]) -> None:
    for key, value in updates.items():
        if key not in OWNED_KEYS:
            raise ValueError(f"key {key!r} is not allowed in config.toml")
        if key in _ID_KEYS and not (isinstance(value, str) and _DIGITS.fullmatch(value)):
            raise ValueError(f"{key} must be digits only")
        if key == "write_capabilities" and isinstance(value, str):
            raise ValueError("write_capabilities must be a list")
        if key == "timezone" and not (isinstance(value, str) and is_known_zone(value)):
            raise ValueError("timezone must be a known time zone name")


def _has_nested(data: Mapping[str, Any]) -> bool:
    return any(
        isinstance(v, dict) or (isinstance(v, list) and any(isinstance(i, dict) for i in v))
        for v in data.values()
    )


def _key_line(key: str) -> re.Pattern[str]:
    return re.compile(rf"^[ \t]*{re.escape(key)}[ \t]*=")


def _same(existing: Any, wanted: Value) -> bool:
    if isinstance(wanted, str):
        return bool(existing == wanted)
    return bool(isinstance(existing, list) and existing == list(wanted))


def merge_settings(text: str, updates: Mapping[str, Value]) -> TomlMerge:
    _validate(updates)
    wanted = {key: f"{key} = {render_value(value)}" for key, value in updates.items()}
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return TomlMerge(text, TomlOutcome.INVALID_TOML)
    if _has_nested(data):
        return TomlMerge(text, TomlOutcome.NEEDS_MANUAL, list(wanted.values()))

    pending = {key: line for key, line in wanted.items() if not _same(data.get(key), updates[key])}
    if not pending:
        return TomlMerge(text, TomlOutcome.UNCHANGED)

    lines = text.splitlines()
    appended: list[str] = []
    for key, new_line in pending.items():
        index = next((i for i, raw in enumerate(lines) if _key_line(key).match(raw)), None)
        if index is None:
            appended.append(new_line)
            continue
        try:
            single = tomllib.loads(lines[index])
        except tomllib.TOMLDecodeError:
            return TomlMerge(text, TomlOutcome.NEEDS_MANUAL, list(pending.values()))
        if key not in single:
            return TomlMerge(text, TomlOutcome.NEEDS_MANUAL, list(pending.values()))
        lines[index] = new_line
    result = "\n".join([*lines, *appended]) + "\n"
    return TomlMerge(result, TomlOutcome.WRITTEN)


def env_shadows(updates: Mapping[str, Value], environ: Mapping[str, str]) -> list[str]:
    """Owned keys whose FEEDHELM_<KEY> variable is set and would override the file."""
    return [key for key in updates if environ.get(f"FEEDHELM_{key.upper()}", "").strip()]
