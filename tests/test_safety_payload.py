"""Canonical payload hash and payload redaction."""

import json

from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.payload import (
    HASH_EXCLUDED_KEYS,
    canonical_hash,
    redact_payload,
    scrub_payload_full,
)


def test_hash_ignores_control_keys_and_none_and_order() -> None:
    base = canonical_hash("demo", {"text": "hi", "n": 1})
    assert base == canonical_hash("demo", {"n": 1, "text": "hi"})
    assert base == canonical_hash(
        "demo",
        {"text": "hi", "n": 1, "dry_run": True, "confirm_token": "x", "idempotency_key": "k", "u": None},
    )
    assert HASH_EXCLUDED_KEYS == {"dry_run", "confirm_token", "idempotency_key"}


def test_hash_changes_with_business_value_and_tool() -> None:
    base = canonical_hash("demo", {"text": "hi"})
    assert base != canonical_hash("demo", {"text": "hi!"})
    assert base != canonical_hash("other", {"text": "hi"})


def test_hash_non_ascii_deterministic() -> None:
    assert canonical_hash("d", {"t": "coração ❤"}) == canonical_hash("d", {"t": "coração ❤"})
    assert len(canonical_hash("d", {})) == 64


def test_redact_truncates_and_drops_secret_keys() -> None:
    r = Redactor()
    out = redact_payload(
        {
            "text": "a" * 500,
            "access_token": "zzz",
            "Authorization": "q",
            "my_key": 1,
            "idempotency_key": "k",
            "ok": 1,
        },
        r,
        max_len=50,
    )
    assert set(out) == {"text", "ok"}
    assert len(out["text"]) <= 60 and out["text"].endswith("…")
    json.dumps(out)


def test_redact_canary_never_survives(canary: str) -> None:
    r = Redactor()
    secret = canary + "-secretvalue"
    r.register(secret)
    out = redact_payload({"a": [f"x {secret} y", {"nested": secret}], secret: 1}, r)
    assert secret not in json.dumps(out)


def test_scrub_full_keeps_long_text_but_removes_secrets(canary: str) -> None:
    r = Redactor()
    secret = canary + "-secretvalue"
    r.register(secret)
    text = "b" * 1000 + secret
    out = scrub_payload_full({"text": text, "token": "t", "k": [1, 2]}, r)
    assert out["text"].startswith("b" * 1000) and secret not in out["text"]
    assert "token" not in out and out["k"] == [1, 2]
