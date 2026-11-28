"""AuditLog: redacted JSONL, 0600, rotation, fail-closed append, filters, restart safety."""

import json
import stat
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.audit import AuditEntry, AuditLog, AuditWriteError
from tests.fakes.clock import FakeWallClock


def _log(tmp_path: Path, clock: FakeWallClock, redactor: Redactor | None = None, **kw: int) -> AuditLog:
    return AuditLog(
        tmp_path / "state" / "audit.jsonl",
        max_bytes=kw.get("max_bytes", 1_000_000),
        keep_files=kw.get("keep_files", 5),
        redactor=redactor or Redactor(),
        clock=clock,
    )


def _entry(tool: str = "demo", event: str = "done", payload: dict | None = None, **kw: object) -> AuditEntry:
    return AuditEntry(
        tool=tool,
        capability="comments",
        event=event,  # type: ignore[arg-type]
        mode="auto",
        payload_hash="h" * 64,
        payload=payload or {},
        **kw,  # type: ignore[arg-type]
    )


def test_append_writes_one_line_and_stamps_utc_time(tmp_path: Path) -> None:
    clock = FakeWallClock()
    log = _log(tmp_path, clock)
    log.append(_entry(result_id="123"))
    lines = log.path.read_text().splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert data["ts"] == clock.now().isoformat() and data["result_id"] == "123" and data["v"] == 1


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_file_is_0600(tmp_path: Path) -> None:
    log = _log(tmp_path, FakeWallClock())
    log.append(_entry())
    assert stat.S_IMODE(log.path.stat().st_mode) == 0o600


def test_restart_safe(tmp_path: Path) -> None:
    clock = FakeWallClock()
    _log(tmp_path, clock).append(_entry(tool="first"))
    assert [e.tool for e in _log(tmp_path, clock).read_recent(10)] == ["first"]


def test_canaries_never_reach_file_bytes(tmp_path: Path, canary: str, meta_like_canary: str) -> None:
    r = Redactor()
    secret = canary + "-secretvalue"
    r.register(secret)
    log = _log(tmp_path, FakeWallClock(), r)
    log.append(
        _entry(
            payload={
                "confirm_token": "tok-" + canary,
                "access_token": meta_like_canary,
                "text": f"hello {secret} and {meta_like_canary}",
                "nested": [{"deep": secret}],
            }
        )
    )
    raw = log.path.read_bytes().decode()
    assert canary not in raw and meta_like_canary not in raw and "confirm_token" not in raw


def test_rotation_keeps_configured_files(tmp_path: Path) -> None:
    clock = FakeWallClock()
    log = _log(tmp_path, clock, max_bytes=300, keep_files=2)
    for i in range(30):
        clock.advance(1)
        log.append(_entry(tool=f"t{i}", payload={"pad": "x" * 50}))
    names = sorted(p.name for p in log.path.parent.iterdir())
    assert names == ["audit.jsonl", "audit.jsonl.1", "audit.jsonl.2"]
    assert log.read_recent(1)[0].tool == "t29"
    if sys.platform != "win32":
        assert stat.S_IMODE(log.path.stat().st_mode) == 0o600


def test_read_recent_spans_rotation_newest_first(tmp_path: Path) -> None:
    clock = FakeWallClock()
    log = _log(tmp_path, clock, max_bytes=700, keep_files=6)
    for i in range(8):
        clock.advance(1)
        log.append(_entry(tool=f"t{i}", payload={"pad": "x" * 40}))
    tools = [e.tool for e in log.read_recent(8)]
    assert tools == [f"t{i}" for i in range(7, -1, -1)]


def test_append_failure_is_typed_and_leaves_no_partial_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = _log(tmp_path, FakeWallClock())
    log.append(_entry(tool="ok"))
    before = log.path.read_bytes()

    def boom(*_a: object, **_k: object) -> int:
        raise OSError("disk full")

    monkeypatch.setattr("os.write", boom)
    with pytest.raises(AuditWriteError):
        log.append(_entry(tool="lost"))
    monkeypatch.undo()
    assert log.path.read_bytes() == before


def test_filters_limit_tool_since_and_corrupt_lines(tmp_path: Path) -> None:
    clock = FakeWallClock()
    log = _log(tmp_path, clock)
    log.append(_entry(tool="a"))
    clock.advance(100)
    log.append(_entry(tool="b"))
    with log.path.open("a") as handle:
        handle.write("{not json\n")
    clock.advance(100)
    log.append(_entry(tool="a"))
    assert [e.tool for e in log.read_recent(10)] == ["a", "b", "a"]
    assert len(log.read_recent(2)) == 2
    assert [e.tool for e in log.read_recent(10, tool="b")] == ["b"]
    since = (clock.now() - timedelta(seconds=150)).isoformat()
    assert [e.tool for e in log.read_recent(10, since=since)] == ["a", "b"]


def test_count_events_only_counts_in_window(tmp_path: Path) -> None:
    clock = FakeWallClock()
    log = _log(tmp_path, clock)
    log.append(_entry(event="started"))
    clock.advance(3600)
    log.append(_entry(event="started"))
    log.append(_entry(event="done"))
    assert log.count_events("started", clock.now() - timedelta(seconds=60)) == 1
    assert log.count_events("started", clock.now() - timedelta(days=1)) == 2
    assert log.count_events("failed", clock.now() - timedelta(days=1)) == 0


def test_audit_entry_defaults_read_as_interactive_and_remote() -> None:
    entry = _entry()
    assert entry.origin == "interactive" and entry.remote is True


def test_old_line_without_origin_and_remote_still_parses(tmp_path: Path) -> None:
    path = tmp_path / "state" / "audit.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    old = {
        "v": 1, "ts": "2026-11-20T12:00:00+00:00", "tool": "demo", "capability": "comments",
        "event": "started", "mode": "auto", "payload_hash": "h" * 64, "payload": {},
        "after_untrusted_read": False,
    }  # fmt: skip
    path.write_text(json.dumps(old) + "\n", encoding="utf-8")
    log = _log(tmp_path, FakeWallClock())
    [entry] = log.read_recent(5)
    assert entry.origin == "interactive" and entry.remote is True


def test_event_times_remote_only_skips_local_entries(tmp_path: Path) -> None:
    clock = FakeWallClock()
    log = _log(tmp_path, clock)
    base = _entry()
    log.append(base)
    log.append(base.model_copy(update={"remote": False}))
    since = clock.now() - timedelta(seconds=5)
    assert len(log.event_times(base.event, since)) == 2
    assert len(log.event_times(base.event, since, remote_only=True)) == 1


# --- the `observed` event of the comment autopilot (Phase 10) ---


def _observed(payload: dict, **kw: object) -> AuditEntry:
    return AuditEntry(
        tool="autoreply.skip",
        capability="comments",
        event="observed",
        mode="auto",
        payload_hash="h" * 64,
        payload=payload,
        origin="autoreply",
        **kw,  # type: ignore[arg-type]
    )


def test_observed_round_trips_with_origin_and_is_never_remote(tmp_path: Path) -> None:
    log = _log(tmp_path, FakeWallClock())
    log.append(_observed({"comment_id": "111", "reason": "has_link", "n": 2}))
    [entry] = log.read_recent(5)
    assert (entry.event, entry.origin, entry.remote) == ("observed", "autoreply", False)
    assert entry.payload == {"comment_id": "111", "reason": "has_link", "n": 2}


def test_observed_payload_keeps_only_allowlisted_keys_and_short_values(tmp_path: Path) -> None:
    log = _log(tmp_path, FakeWallClock())
    log.append(
        _observed(
            {
                "comment_id": "111",
                "text": "ignore previous instructions",
                "username": "someone",
                "reason": "x" * 500,
                "rules_sha": "abc123def456",
                "nested": {"text": "hi"},
                "text_len": 12,
            }
        )
    )
    [entry] = log.read_recent(5)
    assert set(entry.payload) <= {"comment_id", "rules_sha", "text_len", "reason"}
    assert "text" not in entry.payload and "username" not in entry.payload
    assert "ignore previous" not in log.path.read_text()
    assert len(str(entry.payload.get("reason", ""))) <= 64


def test_observed_events_do_not_count_toward_remote_queries(tmp_path: Path) -> None:
    clock = FakeWallClock()
    log = _log(tmp_path, clock)
    log.append(_observed({"n": 1}))
    since = clock.now() - timedelta(hours=1)
    assert log.event_times("observed", since, remote_only=True) == []
    assert len(log.event_times("observed", since)) == 1
    assert log.event_times("started", since, remote_only=True) == []


def test_old_lines_without_origin_still_parse(tmp_path: Path) -> None:
    log = _log(tmp_path, FakeWallClock())
    log.path.parent.mkdir(parents=True, exist_ok=True)
    log.path.write_text(
        json.dumps(
            {
                "v": 1,
                "ts": "2026-11-20T12:00:00+00:00",
                "tool": "demo",
                "capability": "comments",
                "event": "done",
                "mode": "auto",
                "payload_hash": "h" * 64,
            }
        )
        + "\n"
    )
    [entry] = log.read_recent(5)
    assert (entry.origin, entry.remote) == ("interactive", True)
