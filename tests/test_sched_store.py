"""Schedule queue (Phase 8): insert, request-key dedupe, get and list."""

import re
from pathlib import Path

from feedhelm_mcp.safety.store import open_db
from feedhelm_mcp.scheduling.model import (
    SCHEDULE_ID_PATTERN,
    TERMINAL,
    NewSchedule,
    ScheduleState,
)
from feedhelm_mcp.scheduling.store import ScheduleStore
from tests.fakes.clock import FakeWallClock

AT = 1_800_000_000.0


def make(tmp_path: Path, clock: FakeWallClock | None = None) -> ScheduleStore:
    return ScheduleStore(open_db(tmp_path / "safety.db"), clock or FakeWallClock())


def new(key: str = "req-one-0001", at: float = AT, **over: object) -> NewSchedule:
    base: dict[str, object] = {
        "replay_tool": "publish_image",
        "kind": "image",
        "args": {
            "caption": "Olá, mundo ☕",
            "image_url": "https://cdn.example/a.jpg",
            "is_ai_generated": True,
        },
        "payload_hash": "h" * 64,
        "request_key": key,
        "scheduled_at": at,
        "display_tz": "Europe/Lisbon",
        "ig_user_id": "123",
        "after_untrusted_read": False,
        "spool_name": None,
    }
    base.update(over)
    return NewSchedule(**base)  # type: ignore[arg-type]


def test_states_are_exactly_the_seven() -> None:
    assert {s.value for s in ScheduleState} == {
        "queued", "running", "published", "failed", "missed", "cancelled", "unknown",
    }  # fmt: skip
    assert TERMINAL == {
        ScheduleState.PUBLISHED, ScheduleState.FAILED, ScheduleState.MISSED,
        ScheduleState.CANCELLED, ScheduleState.UNKNOWN,
    }  # fmt: skip


def test_insert_stores_a_queued_row(tmp_path: Path) -> None:
    clock = FakeWallClock()
    store = make(tmp_path, clock)
    result = store.insert(new())
    assert result.duplicate is False
    item = result.item
    assert re.fullmatch(SCHEDULE_ID_PATTERN, item.schedule_id)
    assert item.state is ScheduleState.QUEUED
    assert item.created_at == item.updated_at == clock.now().timestamp()
    assert item.scheduled_at == AT and item.display_tz == "Europe/Lisbon"
    assert item.attempts == 0 and item.job_id is None and item.media_id is None
    assert item.reported_at is None


def test_args_round_trip_exactly(tmp_path: Path) -> None:
    store = make(tmp_path)
    item = store.insert(new()).item
    assert store.get(item.schedule_id).args == new().args  # type: ignore[union-attr]
    raw = open_db(tmp_path / "safety.db").execute("SELECT args_json FROM scheduled_posts").fetchone()[0]
    assert "Olá, mundo ☕" in raw
    assert raw.index('"caption"') < raw.index('"image_url"') < raw.index('"is_ai_generated"')


def test_same_request_key_gives_one_row(tmp_path: Path) -> None:
    store = make(tmp_path)
    first = store.insert(new())
    second = store.insert(new(at=AT + 99, payload_hash="z" * 64))
    assert second.duplicate is True
    assert second.item.schedule_id == first.item.schedule_id
    assert second.item.scheduled_at == AT
    assert len(store.list_items(include_done=True)) == 1


def test_get_unknown_is_none(tmp_path: Path) -> None:
    assert make(tmp_path).get("0" * 32) is None


def test_schema_is_idempotent(tmp_path: Path) -> None:
    db = open_db(tmp_path / "safety.db")
    ScheduleStore(db, FakeWallClock())
    ScheduleStore(db, FakeWallClock())


def test_list_orders_pending_by_time_and_hides_done(tmp_path: Path) -> None:
    store = make(tmp_path)
    late = store.insert(new("req-late-0001", AT + 600)).item
    early = store.insert(new("req-early-001", AT)).item
    done = store.insert(new("req-done-0001", AT - 600)).item
    assert store.cancel(done.schedule_id, "sched.cancelled_by_person") == "cancelled"
    assert [i.schedule_id for i in store.list_items()] == [early.schedule_id, late.schedule_id]
    everything = store.list_items(include_done=True)
    assert {i.schedule_id for i in everything} == {early.schedule_id, late.schedule_id, done.schedule_id}


def test_spool_name_and_taint_are_kept(tmp_path: Path) -> None:
    store = make(tmp_path)
    item = store.insert(new(replay_tool="publish_reel_file", kind="reel_file", spool_name="a.mp4",
                            after_untrusted_read=True)).item  # fmt: skip
    got = store.get(item.schedule_id)
    assert got is not None and got.spool_name == "a.mp4" and got.after_untrusted_read is True
