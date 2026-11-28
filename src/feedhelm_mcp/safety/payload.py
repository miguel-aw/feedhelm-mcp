"""Canonical payload hash and payload redaction for approvals and the audit log."""

import hashlib
import json
from typing import Any, Final

from feedhelm_mcp.redact.redactor import Redactor

HASH_EXCLUDED_KEYS: Final = frozenset({"dry_run", "confirm_token", "idempotency_key"})
_SECRET_KEY_PARTS: Final = ("token", "secret", "password", "authorization", "key")
_ELLIPSIS: Final = "…"


def canonical_hash(tool: str, args: dict[str, Any]) -> str:
    """sha256 over tool + business args; control keys and None values never count."""
    business = {k: v for k, v in args.items() if k not in HASH_EXCLUDED_KEYS and v is not None}
    blob = json.dumps(
        {"tool": tool, "args": business}, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(blob.encode("ascii")).hexdigest()


def _secret_named(key: object) -> bool:
    lowered = str(key).lower()
    return any(part in lowered for part in _SECRET_KEY_PARTS)


def _walk(obj: object, max_len: int | None) -> object:
    if isinstance(obj, str):
        if max_len is not None and len(obj) > max_len:
            return obj[:max_len] + _ELLIPSIS
        return obj
    if isinstance(obj, dict):
        return {str(k): _walk(v, max_len) for k, v in obj.items() if not _secret_named(k)}
    if isinstance(obj, (list, tuple)):
        return [_walk(v, max_len) for v in obj]
    return obj


def scrub_payload_full(obj: dict[str, Any], redactor: Redactor) -> dict[str, Any]:
    """Deep-scrubbed copy, no truncation: the person must see the whole payload to approve it."""
    scrubbed = _walk(redactor.scrub_obj(obj), None)
    assert isinstance(scrubbed, dict)  # noqa: S101 - structural invariant of _walk on a dict
    return scrubbed


def redact_payload(obj: dict[str, Any], redactor: Redactor, max_len: int = 200) -> dict[str, Any]:
    """Deep-scrubbed, bounded, JSON-serialisable copy for the audit log."""
    scrubbed = _walk(redactor.scrub_obj(obj), max_len)
    assert isinstance(scrubbed, dict)  # noqa: S101 - structural invariant of _walk on a dict
    return scrubbed


def derived_key(tool: str, args: dict[str, Any]) -> str:
    """Implicit idempotency key (64 hex chars) for tools whose repeat must not post twice."""
    return canonical_hash(tool, args)
