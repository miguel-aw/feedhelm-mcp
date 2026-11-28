"""Schedule queue (Phase 8): atomic, state-guarded transitions, notices and runner state."""

from pathlib import Path

import pytest

from feedhelm_mcp.safety.store import open_db
from feedhelm_mcp.scheduling.model import RunnerKey, ScheduleState
from feedhelm_mcp.scheduling.store import ScheduleStore
from tests.fakes.clock import FakeWallClock
from tests.test_sched_store import AT, make, new

JOB = "a" * 32


def queued(store: ScheduleStore, key: str = "req-one-0001") -> str:
    return store.insert(new(key)).item.schedule_id


def test_claim_wins_once_and_records_the_attempt(tmp_path: Path) -> None:
    clock = FakeWallClock()
    store = make(tmp_path, clock)
    sid = queued(store)
    assert store.claim(sid, JOB) is True
    item = store.get(sid)
    assert item is not None and item.state is ScheduleState.RUNNING
    assert item.job_id == JOB and item.attempts == 1 and item.claimed_at == clock.now().timestamp()
    assert store.claim(sid, "b" * 32) is False
    again = store.get(sid)
    assert again is not None and again.job_id == JOB and again.attempts == 1


def test_two_connections_racing_one_row_exactly_one_wins(tmp_path: Path) -> None:
    clock = FakeWallClock()
    one = ScheduleStore(open_db(tmp_path / "safety.db"), clock)
    two = ScheduleStore(open_db(tmp_path / "safety.db"), clock)
    sid = queued(one)
    results = [one.claim(sid, JOB), two.claim(sid, "b" * 32)]
    assert sorted(results) == [False, True]


def test_finish_only_from_running(tmp_path: Path) -> None:
    store = make(tmp_path)
    sid = queued(store)
    assert store.finish(sid, ScheduleState.PUBLISHED, media_id="m1") is False
    store.claim(sid, JOB)
    assert store.finish(sid, ScheduleState.PUBLISHED, media_id="m1", late_seconds=400) is True
    item = store.get(sid)
    assert item is not None and item.state is ScheduleState.PUBLISHED
    assert item.media_id == "m1" and item.late_seconds == 400
    assert item.finished_at is not None and item.reported_at is None
    assert store.finish(sid, ScheduleState.FAILED, error_key="x.y") is False


def test_finish_rejects_non_final_targets(tmp_path: Path) -> None:
    store = make(tmp_path)
    sid = queued(store)
    store.claim(sid, JOB)
    for bad in (ScheduleState.QUEUED, ScheduleState.RUNNING, ScheduleState.MISSED, ScheduleState.CANCELLED):
        with pytest.raises(ValueError):
            store.finish(sid, bad)


@pytest.mark.parametrize("to", [ScheduleState.FAILED, ScheduleState.UNKNOWN])
def test_finish_failed_and_unknown_keep_error(to: ScheduleState, tmp_path: Path) -> None:
    store = make(tmp_path)
    sid = queued(store)
    store.claim(sid, JOB)
    assert store.finish(sid, to, error_key="publish.some_key") is True
    item = store.get(sid)
    assert item is not None and item.state is to and item.error_key == "publish.some_key"


def test_mark_missed_only_from_queued(tmp_path: Path) -> None:
    store = make(tmp_path)
    sid = queued(store)
    assert store.mark_missed(sid, "sched.missed") is True
    item = store.get(sid)
    assert item is not None and item.state is ScheduleState.MISSED and item.error_key == "sched.missed"
    assert item.finished_at is not None
    assert store.mark_missed(sid, "sched.missed") is False
    other = queued(store, "req-two-0002")
    store.claim(other, JOB)
    assert store.mark_missed(other, "sched.missed") is False


def test_requeue_only_from_running_keeps_job_id(tmp_path: Path) -> None:
    store = make(tmp_path)
    sid = queued(store)
    assert store.requeue(sid) is False
    store.claim(sid, JOB)
    assert store.requeue(sid) is True
    item = store.get(sid)
    assert item is not None and item.state is ScheduleState.QUEUED
    assert item.job_id == JOB and item.claimed_at is None and item.attempts == 1


def test_cancel_results(tmp_path: Path) -> None:
    store = make(tmp_path)
    sid = queued(store)
    assert store.cancel("f" * 32, "k") == "not_found"
    assert store.cancel(sid, "sched.cancelled_by_person") == "cancelled"
    item = store.get(sid)
    assert item is not None and item.state is ScheduleState.CANCELLED
    assert item.error_key == "sched.cancelled_by_person" and item.finished_at is not None
    assert store.cancel(sid, "k") == "already_done"
    running = queued(store, "req-run-00001")
    store.claim(running, JOB)
    assert store.cancel(running, "k") == "running"
    got = store.get(running)
    assert got is not None and got.state is ScheduleState.RUNNING and got.error_key is None


def test_cancel_after_publish_changes_nothing(tmp_path: Path) -> None:
    store = make(tmp_path)
    sid = queued(store)
    store.claim(sid, JOB)
    store.finish(sid, ScheduleState.PUBLISHED, media_id="m")
    assert store.cancel(sid, "k") == "already_done"
    got = store.get(sid)
    assert got is not None and got.state is ScheduleState.PUBLISHED


def test_reschedule_from_queued_and_missed_clears_notice_state(tmp_path: Path) -> None:
    store = make(tmp_path)
    sid = queued(store)
    store.mark_missed(sid, "sched.missed")
    store.mark_reported([sid])
    assert store.reschedule(sid, AT + 5000, "America/New_York") == "rescheduled"
    item = store.get(sid)
    assert item is not None and item.state is ScheduleState.QUEUED
    assert item.scheduled_at == AT + 5000 and item.display_tz == "America/New_York"
    assert item.error_key is None and item.finished_at is None and item.reported_at is None
    assert store.reschedule(sid, AT + 6000, "America/New_York") == "rescheduled"


def test_reschedule_keeps_attempts(tmp_path: Path) -> None:
    store = make(tmp_path)
    sid = queued(store)
    store.claim(sid, JOB)
    store.requeue(sid)
    assert store.reschedule(sid, AT + 1, "UTC") == "rescheduled"
    item = store.get(sid)
    assert item is not None and item.attempts == 1


@pytest.mark.parametrize("final", ["published", "failed", "unknown", "cancelled", "running"])
def test_reschedule_refused_elsewhere(final: str, tmp_path: Path) -> None:
    store = make(tmp_path)
    sid = queued(store)
    store.claim(sid, JOB)
    if final == "cancelled":
        store.requeue(sid)
        store.cancel(sid, "k")
    elif final != "running":
        store.finish(sid, ScheduleState(final), media_id="m" if final == "published" else None)
    before = store.get(sid)
    assert store.reschedule(sid, AT + 9, "UTC") == "not_allowed"
    assert store.get(sid) == before
    assert store.reschedule("e" * 32, AT, "UTC") == "not_found"


def test_cancel_all_queued_leaves_running(tmp_path: Path) -> None:
    store = make(tmp_path)
    a, b, c = queued(store, "req-aaaaaaaa"), queued(store, "req-bbbbbbbb"), queued(store, "req-cccccccc")
    store.claim(c, JOB)
    assert store.cancel_all_queued("sched.cancelled_by_uninstall") == 2
    states = {i: store.get(i).state for i in (a, b, c)}  # type: ignore[union-attr]
    assert states == {a: ScheduleState.CANCELLED, b: ScheduleState.CANCELLED, c: ScheduleState.RUNNING}


def test_unreported_and_mark_reported(tmp_path: Path) -> None:
    store = make(tmp_path)
    a, b = queued(store, "req-aaaaaaaa"), queued(store, "req-bbbbbbbb")
    store.mark_missed(a, "sched.missed")
    assert [i.schedule_id for i in store.unreported()] == [a]
    store.mark_reported([a])
    assert store.unreported() == []
    assert store.get(b).reported_at is None  # type: ignore[union-attr]


def test_runner_state_set_get_delete_clear(tmp_path: Path) -> None:
    clock = FakeWallClock()
    store = make(tmp_path, clock)
    assert store.runner_get(RunnerKey.LAST_TICK_AT) is None
    store.runner_set(RunnerKey.LAST_TICK_AT, "100")
    store.runner_set(RunnerKey.LAST_TICK_AT, "200")
    store.runner_set(RunnerKey.HALTED_REASON, "x")
    assert store.runner_get(RunnerKey.LAST_TICK_AT) == "200"
    store.runner_delete(RunnerKey.HALTED_REASON)
    assert store.runner_get(RunnerKey.HALTED_REASON) is None
    store.clear_runner_state()
    assert store.runner_get(RunnerKey.LAST_TICK_AT) is None


def test_missed_spool_due(tmp_path: Path) -> None:
    clock = FakeWallClock()
    store = make(tmp_path, clock)
    old = store.insert(new("req-old-00001", replay_tool="publish_reel_file", kind="reel_file",
                           spool_name="old.mp4")).item.schedule_id  # fmt: skip
    plain = queued(store, "req-plain-001")
    store.mark_missed(old, "sched.missed")
    store.mark_missed(plain, "sched.missed")
    cutoff = clock.now().timestamp() + 10
    assert [i.schedule_id for i in store.missed_spool_due(cutoff)] == [old]
    assert store.missed_spool_due(clock.now().timestamp() - 10) == []


def test_threaded_claim_race_has_one_winner(tmp_path: Path) -> None:
    import threading

    clock = FakeWallClock()
    sid = queued(ScheduleStore(open_db(tmp_path / "safety.db"), clock))
    wins: list[bool] = []

    def worker(job: str) -> None:
        wins.append(ScheduleStore(open_db(tmp_path / "safety.db"), clock).claim(sid, job))

    threads = [threading.Thread(target=worker, args=(c * 32,)) for c in "abcd"]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(wins) == [False, False, False, True]
