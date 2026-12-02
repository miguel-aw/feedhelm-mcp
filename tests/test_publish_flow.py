"""Pure publish step machine: one decision per snapshot, double publish impossible."""

import itertools
from dataclasses import replace
from pathlib import Path
from typing import get_args

import pytest

from feedhelm_mcp.publish.flow import Action, JobKind, JobSnapshot, JobState, next_action

STATUSES: list[str | None] = [None, "IN_PROGRESS", "FINISHED", "ERROR", "EXPIRED", "PUBLISHED", "UNKNOWN"]
BUDGETS = [0.0, 10.0]
NON_TERMINAL = [s for s in get_args(JobState.__value__) if s not in ("done", "failed")]
FLOW = Path(__file__).resolve().parent.parent / "src" / "feedhelm_mcp" / "publish" / "flow.py"


def snap(**kw: object) -> JobSnapshot:
    base = JobSnapshot(
        state="new",
        kind="image",
        child_ids=(),
        expected_children=0,
        container_id=None,
        object_key=None,
        publish_sent_at=None,
        media_id=None,
        cleanup_wanted=False,
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def act(s: JobSnapshot, status: str | None = None, budget: float = 10.0) -> Action:
    return next_action(s, status, budget_left=budget)  # type: ignore[arg-type]


def test_vocabulary_is_complete() -> None:
    assert set(get_args(JobState.__value__)) == {
        "new", "uploaded", "container_created", "processing", "publishing",
        "published", "verified", "done", "failed", "unknown",
    }  # fmt: skip
    assert set(get_args(JobKind.__value__)) == {
        "image", "carousel", "reel_url", "reel_file", "reel_resumable", "image_file", "carousel_file",
        "story_url", "story_file",
    }  # fmt: skip
    assert set(get_args(Action.__value__)) == {
        "UPLOAD", "CREATE_CHILDREN", "CREATE_CONTAINER", "POLL", "WAIT", "REPORT_PROCESSING",
        "PUBLISH", "READ_BACK", "CLEANUP", "RECONCILE", "REPORT_UNKNOWN", "FAIL", "DONE",
    }  # fmt: skip


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"kind": "reel_file", "state": "new"}, "UPLOAD"),
        ({"kind": "reel_file", "state": "uploaded", "object_key": "k/a.mp4"}, "CREATE_CONTAINER"),
        ({"kind": "carousel", "expected_children": 3, "child_ids": ("1",)}, "CREATE_CHILDREN"),
        ({"kind": "carousel", "expected_children": 3, "child_ids": ("1", "2", "3")}, "CREATE_CONTAINER"),
        ({"kind": "image"}, "CREATE_CONTAINER"),
        ({"kind": "reel_url"}, "CREATE_CONTAINER"),
        ({"kind": "reel_resumable"}, "CREATE_CONTAINER"),
        ({"kind": "reel_resumable", "state": "container_created", "container_id": "c1"}, "UPLOAD"),
        ({"kind": "reel_resumable", "state": "uploaded", "container_id": "c1"}, "POLL"),
    ],
)
def test_creation_steps(kw: dict[str, object], expected: str) -> None:
    assert act(snap(**kw)) == expected


def test_container_polling_and_budget() -> None:
    s = snap(state="container_created", container_id="c1")
    assert act(s, None) == "POLL"
    assert act(s, "IN_PROGRESS", 5.0) == "WAIT"
    assert act(s, "IN_PROGRESS", 0.0) == "REPORT_PROCESSING"
    assert act(s, "FINISHED") == "PUBLISH"
    assert act(s, "ERROR") == "FAIL"
    assert act(s, "EXPIRED") == "FAIL"
    assert act(s, "PUBLISHED") == "RECONCILE"


def test_finished_in_processing_state_publishes_when_nothing_was_sent() -> None:
    assert act(snap(state="processing", container_id="c1"), "FINISHED") == "PUBLISH"


def test_published_verified_and_cleanup() -> None:
    assert act(snap(state="published", container_id="c1", media_id="m1")) == "READ_BACK"
    assert (
        act(snap(state="verified", container_id="c1", media_id="m1", object_key="k", cleanup_wanted=True))
        == "CLEANUP"
    )
    assert act(snap(state="verified", container_id="c1", media_id="m1", object_key="k")) == "DONE"
    assert act(snap(state="verified", container_id="c1", media_id="m1", cleanup_wanted=True)) == "DONE"


@pytest.mark.parametrize("status", STATUSES)
def test_terminal_states_ignore_the_status(status: str | None) -> None:
    assert act(snap(state="done", media_id="m"), status) == "DONE"
    assert act(snap(state="failed"), status) == "FAIL"


@pytest.mark.parametrize("status", [s for s in STATUSES if s != "PUBLISHED"])
def test_published_container_always_reconciles_never_publishes(status: str | None) -> None:
    for state in NON_TERMINAL:
        if state in ("published", "verified"):
            continue
        s = snap(state=state, container_id="c1", kind="reel_file", object_key="k")
        assert act(s, "PUBLISHED") == "RECONCILE", state
    assert status is None or status != "PUBLISHED"


def test_exhaustive_publish_sent_never_creates_or_publishes_again() -> None:
    forbidden = {"PUBLISH", "CREATE_CONTAINER", "CREATE_CHILDREN", "UPLOAD"}
    checked = 0
    for state, kind, status, budget, container, cleanup in itertools.product(
        get_args(JobState.__value__),
        get_args(JobKind.__value__),
        STATUSES,
        BUDGETS,
        (None, "c1"),
        (False, True),
    ):
        s = snap(
            state=state,
            kind=kind,
            container_id=container,
            publish_sent_at=1.0,
            media_id=None,
            expected_children=2,
            child_ids=("1",),
            cleanup_wanted=cleanup,
            object_key="k",
        )
        result = act(s, status, budget)
        assert result not in forbidden, (state, kind, status, budget, container)
        if state not in ("done", "failed"):
            allowed = {"RECONCILE", "REPORT_UNKNOWN", "POLL"}
            assert result in allowed, (state, kind, status, result)
            if status == "PUBLISHED":
                assert result == "RECONCILE"
            elif status is not None:
                assert result == "REPORT_UNKNOWN"
        checked += 1
    assert (
        checked
        == len(get_args(JobState.__value__)) * len(get_args(JobKind.__value__)) * len(STATUSES) * 2 * 2 * 2
    )


def test_exhaustive_state_status_budget_always_returns_an_action() -> None:
    valid = set(get_args(Action.__value__))
    for state, kind, status, budget in itertools.product(
        get_args(JobState.__value__), get_args(JobKind.__value__), STATUSES, BUDGETS
    ):
        for container in (None, "c1"):
            result = act(
                snap(state=state, kind=kind, container_id=container, expected_children=2), status, budget
            )
            assert result in valid


def test_carousel_with_parent_container_never_recreates_children() -> None:
    for state in NON_TERMINAL:
        s = snap(state=state, kind="carousel", expected_children=3, child_ids=("1",), container_id="c1")
        for status in STATUSES:
            assert act(s, status) != "CREATE_CHILDREN"


def test_container_state_without_container_id_is_unknown_not_a_recreate() -> None:
    assert act(snap(state="container_created")) == "REPORT_UNKNOWN"
    assert act(snap(state="unknown")) == "REPORT_UNKNOWN"


def test_flow_is_pure() -> None:
    tree = FLOW.read_text(encoding="utf-8")
    for banned in ("sqlite3", "httpx", "anyio", "import os", "time", "asyncio"):
        assert f"import {banned}" not in tree and f"from {banned}" not in tree, banned
