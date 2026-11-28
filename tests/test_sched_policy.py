"""Pure runner rules (Phase 8): late policy, tick plan, offline gap, outcome mapping, spool pruning."""

import pytest

from feedhelm_mcp.graph.errors import ErrorKind
from feedhelm_mcp.scheduling.model import MAX_ATTEMPTS, ScheduledItem, ScheduleState
from feedhelm_mcp.scheduling.policy import (
    Gap,
    LateDecision,
    SchedulePolicy,
    Transition,
    late_decision,
    late_seconds,
    map_outcome,
    offline_gap,
    plan_tick,
    spool_prune_due,
)

NOW = 2_000_000_000.0
DAY = 86_400.0


def policy(**over: object) -> SchedulePolicy:
    base: dict[str, object] = {
        "late_policy": "publish_within_grace",
        "grace_minutes": 120,
        "on_time_seconds": 300,
        "max_per_tick": 1,
        "gap_seconds": 180,
        "missed_keep_days": 7,
    }
    base.update(over)
    return SchedulePolicy(**base)  # type: ignore[arg-type]


def item(
    sid: str = "a",
    at: float = NOW,
    state: ScheduleState = ScheduleState.QUEUED,
    spool: str | None = None,
    finished: float | None = None,
) -> ScheduledItem:
    return ScheduledItem(
        schedule_id=sid, replay_tool="publish_image", kind="image", args={}, payload_hash="h",
        request_key="k" + sid, scheduled_at=at, display_tz="UTC", state=state, ig_user_id="1",
        after_untrusted_read=False, spool_name=spool, job_id=None, attempts=0, media_id=None,
        error_key=None, late_seconds=None, created_at=0.0, updated_at=0.0, claimed_at=None,
        finished_at=finished, reported_at=None,
    )  # fmt: skip


def test_not_due_waits() -> None:
    assert late_decision(NOW + 1, NOW, policy()) is LateDecision.WAIT


def test_due_exactly_now_publishes() -> None:
    assert late_decision(NOW, NOW, policy()) is LateDecision.PUBLISH


def test_grace_edge_publish_then_miss() -> None:
    p = policy()
    assert late_decision(NOW - 7200, NOW, p) is LateDecision.PUBLISH
    assert late_decision(NOW - 7201, NOW, p) is LateDecision.MISS


def test_never_late_edges() -> None:
    p = policy(late_policy="never_late")
    assert late_decision(NOW - 300, NOW, p) is LateDecision.PUBLISH
    assert late_decision(NOW - 301, NOW, p) is LateDecision.MISS


def test_grace_zero_means_on_time_only() -> None:
    p = policy(grace_minutes=0)
    assert late_decision(NOW - 300, NOW, p) is LateDecision.PUBLISH
    assert late_decision(NOW - 301, NOW, p) is LateDecision.MISS


def test_running_is_resumed_never_missed() -> None:
    old_running = item("r", NOW - 30 * DAY, ScheduleState.RUNNING)
    plan = plan_tick([old_running], NOW, policy())
    assert plan.resume == (old_running,) and plan.miss == () and plan.claim == ()


def test_past_grace_is_missed_in_grace_is_claimed_future_ignored() -> None:
    gone = item("gone", NOW - 8000)
    ok = item("ok", NOW - 60)
    future = item("future", NOW + 60)
    plan = plan_tick([gone, ok, future], NOW, policy())
    assert plan.miss == (gone,) and plan.claim == (ok,) and plan.resume == ()


def test_terminal_items_are_ignored() -> None:
    items = [item(str(i), NOW - 10, s) for i, s in enumerate(
        [ScheduleState.PUBLISHED, ScheduleState.FAILED, ScheduleState.MISSED,
         ScheduleState.CANCELLED, ScheduleState.UNKNOWN])]  # fmt: skip
    plan = plan_tick(items, NOW, policy())
    assert plan.resume == plan.miss == plan.claim == ()


def test_five_overdue_one_per_tick_oldest_first() -> None:
    items = [item(str(i), NOW - 600 - i * 10) for i in range(5)]  # item 4 is the oldest
    first = plan_tick(items, NOW, policy())
    assert [i.schedule_id for i in first.claim] == ["4"]
    rest = [i for i in items if i.schedule_id != "4"]
    again = plan_tick([item("4", NOW - 640, ScheduleState.RUNNING), *rest], NOW, policy())
    assert [i.schedule_id for i in again.claim] == ["3"]
    assert [i.schedule_id for i in again.resume] == ["4"]


def test_claim_cap_follows_max_per_tick() -> None:
    items = [item(str(i), NOW - 60 - i) for i in range(5)]
    assert len(plan_tick(items, NOW, policy(max_per_tick=3)).claim) == 3


def test_offline_gap() -> None:
    assert offline_gap(None, NOW, 180) is None
    assert offline_gap(NOW - 180, NOW, 180) is None
    assert offline_gap(NOW - 181, NOW, 180) == Gap(NOW - 181, NOW)


def test_late_seconds() -> None:
    assert late_seconds(NOW + 300, NOW, 300) is None
    assert late_seconds(NOW + 301, NOW, 300) == 301
    assert late_seconds(NOW - 5, NOW, 300) is None


@pytest.mark.parametrize(
    ("state", "spool", "finished", "expected"),
    [
        (ScheduleState.QUEUED, "a.mp4", None, False),
        (ScheduleState.RUNNING, "a.mp4", None, False),
        (ScheduleState.MISSED, "a.mp4", NOW - 6 * DAY, False),
        (ScheduleState.MISSED, "a.mp4", NOW - 8 * DAY, True),
        (ScheduleState.MISSED, None, NOW - 8 * DAY, False),
        (ScheduleState.PUBLISHED, "a.mp4", NOW - 1, True),
        (ScheduleState.FAILED, "a.mp4", NOW - 1, True),
        (ScheduleState.CANCELLED, "a.mp4", NOW - 1, True),
        (ScheduleState.UNKNOWN, "a.mp4", NOW - 1, True),
        (ScheduleState.PUBLISHED, None, NOW - 1, False),
    ],
)
def test_spool_prune_due(
    state: ScheduleState, spool: str | None, finished: float | None, expected: bool
) -> None:
    assert spool_prune_due(item(state=state, spool=spool, finished=finished), NOW, 7) is expected


def test_the_policy_module_has_no_settings_import() -> None:
    import feedhelm_mcp.scheduling.policy as mod

    assert "Settings" not in vars(mod)


# outcome mapping

RL, LOCK = ErrorKind.RATE_LIMITED.value, ErrorKind.ACCOUNT_LOCKED.value


@pytest.mark.parametrize("state", ["published", "verified", "done"])
def test_success_states_publish(state: str) -> None:
    assert map_outcome(state, None, 1) is Transition.PUBLISHED


def test_unknown_stays_unknown() -> None:
    assert map_outcome("unknown", None, 1) is Transition.UNKNOWN


def test_rate_limit_requeues_until_the_attempt_cap() -> None:
    assert map_outcome("failed", RL, MAX_ATTEMPTS - 1) is Transition.REQUEUE
    assert map_outcome("failed", RL, MAX_ATTEMPTS) is Transition.FAILED


def test_account_lock_halts_and_never_requeues() -> None:
    for attempts in (0, 1, MAX_ATTEMPTS, MAX_ATTEMPTS + 5):
        assert map_outcome("failed", LOCK, attempts) is Transition.HALT_AND_FAIL


def test_other_failures_are_final() -> None:
    assert map_outcome("failed", ErrorKind.MEDIA_FETCH.value, 1) is Transition.FAILED
    assert map_outcome("failed", None, 1) is Transition.FAILED


def test_absent_job_requeues_then_fails() -> None:
    assert map_outcome(None, None, 1) is Transition.REQUEUE
    assert map_outcome(None, None, MAX_ATTEMPTS) is Transition.FAILED


@pytest.mark.parametrize("state", ["new", "uploaded", "container_created", "processing", "publishing"])
def test_in_flight_states_resume(state: str) -> None:
    assert map_outcome(state, None, 1) is Transition.RESUME
