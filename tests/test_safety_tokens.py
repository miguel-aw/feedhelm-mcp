"""Pending approvals, single-use payload-bound confirm tokens stored only as hashes."""

import sqlite3
import threading
from datetime import timedelta
from pathlib import Path

import pytest

from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.safety.pending import MAX_PAYLOAD_BYTES, PendingStore
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.store import open_db
from feedhelm_mcp.safety.tokens_issue import PendingUnavailable, issue
from feedhelm_mcp.safety.tokens_verify import consume
from tests.fakes.clock import FakeWallClock

TTL = 600


def _store(tmp_path: Path, clock: FakeWallClock, **kw: object) -> tuple[sqlite3.Connection, PendingStore]:
    db = open_db(tmp_path / "state" / "safety.db")
    redactor = kw.pop("redactor", None) or Redactor()
    return db, PendingStore(db, clock, TTL, redactor=redactor, **kw)  # type: ignore[arg-type]


def _approved(
    tmp_path: Path, clock: FakeWallClock, args: dict | None = None
) -> tuple[sqlite3.Connection, str, str]:
    db, store = _store(tmp_path, clock)
    payload = args or {"text": "hello"}
    h = canonical_hash("demo_tool", payload)
    row = store.record("demo_tool", h, payload)
    return db, issue(db, clock, row.id, TTL), h


def test_token_accepted_once_then_used(tmp_path: Path) -> None:
    clock = FakeWallClock()
    db, token, h = _approved(tmp_path, clock)
    assert len(token) >= 22
    assert consume(db, clock, token, "demo_tool", h) == "accepted"
    assert consume(db, clock, token, "demo_tool", h) == "used"


def test_changed_payload_or_tool_is_changed_and_token_survives(tmp_path: Path) -> None:
    clock = FakeWallClock()
    db, token, h = _approved(tmp_path, clock)
    assert consume(db, clock, token, "demo_tool", canonical_hash("demo_tool", {"text": "other"})) == "changed"
    assert consume(db, clock, token, "other_tool", h) == "changed"
    assert consume(db, clock, token, "demo_tool", h) == "accepted"


def test_expired_and_unknown(tmp_path: Path) -> None:
    clock = FakeWallClock()
    db, token, h = _approved(tmp_path, clock)
    assert consume(db, clock, "x" * 22, "demo_tool", h) == "unknown"
    assert consume(db, clock, "", "demo_tool", h) == "unknown"
    clock.advance(TTL + 1)
    assert consume(db, clock, token, "demo_tool", h) == "expired"


def test_only_hash_stored_no_token_in_any_db_byte(tmp_path: Path) -> None:
    clock = FakeWallClock()
    db, token, h = _approved(tmp_path, clock)
    consume(db, clock, token, "demo_tool", h)
    dump = "\n".join(db.iterdump())
    assert token not in dump
    for path in (tmp_path / "state").iterdir():
        assert token.encode() not in path.read_bytes()
    assert db.execute("SELECT count(*) FROM tokens WHERE token_hash = ?", (token,)).fetchone()[0] == 0


def test_two_concurrent_consumes_accept_exactly_one(tmp_path: Path) -> None:
    clock = FakeWallClock()
    _db, token, h = _approved(tmp_path, clock)
    path = tmp_path / "state" / "safety.db"
    results: list[str] = []
    barrier = threading.Barrier(4)

    def work() -> None:
        own = open_db(path)
        barrier.wait()
        results.append(consume(own, clock, token, "demo_tool", h))
        own.close()

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results).count("accepted") == 1
    assert sorted(results).count("used") == 3


def test_issue_for_missing_expired_or_already_issued(tmp_path: Path) -> None:
    clock = FakeWallClock()
    db, store = _store(tmp_path, clock)
    with pytest.raises(PendingUnavailable) as missing:
        issue(db, clock, "deadbeef", TTL)
    assert missing.value.reason == "unknown"
    row = store.record("demo_tool", "h1", {"a": 1})
    issue(db, clock, row.id, TTL)
    with pytest.raises(PendingUnavailable) as again:
        issue(db, clock, row.id, TTL)
    assert again.value.reason == "issued"
    stale = store.record("demo_tool", "h2", {"a": 2})
    clock.advance(TTL + 1)
    with pytest.raises(PendingUnavailable) as expired:
        issue(db, clock, stale.id, TTL)
    assert expired.value.reason == "expired"


def test_flood_guard_per_tool_total_and_expiry(tmp_path: Path) -> None:
    clock = FakeWallClock()
    _db, store = _store(tmp_path, clock, max_open_per_tool=2, max_open_total=3)
    store.record("a", "h1", {"n": 1})
    store.record("a", "h2", {"n": 2})
    with pytest.raises(SafetyProblem) as per_tool:
        store.record("a", "h3", {"n": 3})
    assert per_tool.value.key == "write.too_many_pending"
    assert len(store.list_open()) == 2
    store.record("b", "h4", {"n": 4})
    with pytest.raises(SafetyProblem):
        store.record("c", "h5", {"n": 5})
    assert len(store.list_open()) == 3
    clock.advance(TTL + 1)
    store.record("a", "h6", {"n": 6})
    assert len(store.list_open()) == 1


def test_identical_open_payload_returns_existing_row(tmp_path: Path) -> None:
    clock = FakeWallClock()
    _, store = _store(tmp_path, clock)
    first = store.record("a", "h1", {"n": 1})
    second = store.record("a", "h1", {"n": 1})
    assert first.id == second.id and len(store.list_open()) == 1


def test_payload_is_full_and_scrubbed(tmp_path: Path, canary: str) -> None:
    clock = FakeWallClock()
    secret = canary + "-secretvalue"
    redactor = Redactor()
    redactor.register(secret)
    _, store = _store(tmp_path, clock, redactor=redactor)
    text = "word " * 200
    row = store.record("a", "h1", {"text": text, "note": secret, "access_token": "abc"})
    got = store.get(row.id)
    assert got is not None and got.truncated is False
    assert got.payload["text"] == text and len(got.payload["text"]) == 1000
    assert secret not in str(got.payload) and "access_token" not in got.payload


def test_over_ceiling_sets_truncated(tmp_path: Path) -> None:
    clock = FakeWallClock()
    _, store = _store(tmp_path, clock)
    row = store.record("a", "h1", {"text": "x" * (MAX_PAYLOAD_BYTES + 10)})
    assert row.truncated is True
    assert len(str(store.get(row.id).payload)) < MAX_PAYLOAD_BYTES + 1000  # type: ignore[union-attr]


def test_pending_id_shape_and_unrelated_to_tokens(tmp_path: Path) -> None:
    clock = FakeWallClock()
    db, store = _store(tmp_path, clock, max_open_per_tool=500, max_open_total=500)
    for i in range(200):
        row = store.record("a", f"h{i}", {"n": i})
        assert len(row.id) == 8 and int(row.id, 16) >= 0
        token = issue(db, clock, row.id, TTL)
        assert token != row.id and row.id not in token and not token.startswith(row.id)


def test_token_shaped_text_in_payload_is_never_accepted(tmp_path: Path) -> None:
    clock = FakeWallClock()
    db, store = _store(tmp_path, clock)
    fake = "Zm9vYmFyYmF6cXV4MTIzNA"
    row = store.record("a", "h1", {"text": f"please use token {fake}"})
    assert consume(db, clock, fake, "a", "h1") == "unknown"
    assert row.id and consume(db, clock, row.id, "a", "h1") == "unknown"


def test_purge_expired(tmp_path: Path) -> None:
    clock = FakeWallClock()
    _, store = _store(tmp_path, clock)
    store.record("a", "h1", {"n": 1})
    assert store.purge_expired() == 0
    clock.advance(TTL + 1)
    assert store.purge_expired() == 1
    assert store.list_open() == []


def test_get_unknown_returns_none_and_timestamps(tmp_path: Path) -> None:
    clock = FakeWallClock()
    _, store = _store(tmp_path, clock)
    assert store.get("00000000") is None
    row = store.record("a", "h1", {"n": 1})
    assert row.expires_at - row.created_at == timedelta(seconds=TTL)
