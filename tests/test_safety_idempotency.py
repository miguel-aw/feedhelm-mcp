"""Idempotency keys: prior outcome returned, mismatch flagged, started never retried, restart safe."""

from pathlib import Path

from feedhelm_mcp.safety.idempotency import IdempotencyStore
from feedhelm_mcp.safety.store import open_db
from tests.fakes.clock import FakeWallClock

WINDOW = 3600


def _store(tmp_path: Path, clock: FakeWallClock) -> IdempotencyStore:
    return IdempotencyStore(open_db(tmp_path / "state" / "safety.db"), clock, WINDOW)


def test_unseen_key_is_new(tmp_path: Path) -> None:
    assert _store(tmp_path, FakeWallClock()).lookup("key-00001", "t", "h") == ("new", None, False)


def test_begin_then_finish_done_returns_result(tmp_path: Path) -> None:
    store = _store(tmp_path, FakeWallClock())
    assert store.begin("key-00001", "t", "h") is True
    assert store.lookup("key-00001", "t", "h") == ("in_flight", None, False)
    store.finish("key-00001", "done", "999")
    assert store.lookup("key-00001", "t", "h") == ("done", "999", False)
    assert store.begin("key-00001", "t", "h") is False


def test_mismatch_on_other_payload_or_tool(tmp_path: Path) -> None:
    store = _store(tmp_path, FakeWallClock())
    store.begin("key-00001", "t", "h")
    store.finish("key-00001", "done", "1")
    assert store.lookup("key-00001", "t", "other")[2] is True
    assert store.lookup("key-00001", "other", "h")[2] is True


def test_stale_started_is_unknown_never_new(tmp_path: Path) -> None:
    clock = FakeWallClock()
    store = _store(tmp_path, clock)
    store.begin("key-00001", "t", "h")
    clock.advance(WINDOW + 1)
    assert store.lookup("key-00001", "t", "h")[0] == "unknown"
    assert store.begin("key-00001", "t", "h") is False


def test_finished_keys_expire_after_window(tmp_path: Path) -> None:
    clock = FakeWallClock()
    store = _store(tmp_path, clock)
    store.begin("key-00001", "t", "h")
    store.finish("key-00001", "done", "1")
    clock.advance(WINDOW + 1)
    assert store.lookup("key-00001", "t", "h") == ("new", None, False)
    assert store.begin("key-00001", "t", "other") is True


def test_failed_is_reported_and_may_be_begun_again(tmp_path: Path) -> None:
    store = _store(tmp_path, FakeWallClock())
    store.begin("key-00001", "t", "h")
    store.finish("key-00001", "failed", None)
    assert store.lookup("key-00001", "t", "h")[0] == "failed"
    assert store.begin("key-00001", "t", "h") is True


def test_unknown_outcome_is_kept_unknown(tmp_path: Path) -> None:
    store = _store(tmp_path, FakeWallClock())
    store.begin("key-00001", "t", "h")
    store.finish("key-00001", "unknown", None)
    assert store.lookup("key-00001", "t", "h")[0] == "unknown"
    assert store.begin("key-00001", "t", "h") is False


def test_state_survives_new_store_on_same_db(tmp_path: Path) -> None:
    clock = FakeWallClock()
    first = _store(tmp_path, clock)
    first.begin("key-00001", "t", "h")
    first.finish("key-00001", "done", "7")
    assert _store(tmp_path, clock).lookup("key-00001", "t", "h") == ("done", "7", False)
