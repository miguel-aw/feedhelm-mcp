"""A tiny local cache of the token's granted scope NAMES (never the token), written by `verify`/`doctor`.

The tool path only reads it and never calls debug_token (by design). File: state dir, mode 0600,
JSON `{"scopes": [...], "checked_at": <epoch seconds>}`. Unreadable or malformed means unknown.
"""

import contextlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

CACHE_FILE_NAME: Final = "granted-scopes.json"
MAX_AGE_SECONDS: Final = 24 * 3600
_FILE_MODE: Final = 0o600


@dataclass(frozen=True)
class ScopeCache:
    scopes: frozenset[str]
    checked_at: float

    def fresh(self, now: float) -> bool:
        return 0 <= now - self.checked_at <= MAX_AGE_SECONDS


def write_scope_cache(state_dir: Path, scopes: list[str], now: float) -> None:
    """Best effort: a cache that cannot be written just leaves the preview saying 'run doctor'."""
    with contextlib.suppress(OSError):
        state_dir.mkdir(parents=True, exist_ok=True)
        target = state_dir / CACHE_FILE_NAME
        partial = target.with_suffix(".tmp")
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, _FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"scopes": sorted(set(scopes)), "checked_at": now}, handle)
        partial.replace(target)


def read_scope_cache(state_dir: Path) -> ScopeCache | None:
    try:
        raw = json.loads((state_dir / CACHE_FILE_NAME).read_text(encoding="utf-8"))
        scopes = raw["scopes"]
        checked = float(raw["checked_at"])
        if not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes):
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return ScopeCache(frozenset(scopes), checked)


def granted_if_fresh(cache: ScopeCache | None, now: float) -> frozenset[str] | None:
    return cache.scopes if cache is not None and cache.fresh(now) else None
