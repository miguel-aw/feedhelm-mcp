"""Pure publish step machine: from a persisted snapshot, decide the single next step.

No I/O and no clock: the executor persists a step, performs it, persists the result and asks again.
Safety rules, in order of precedence:
  1. Terminal states stay terminal.
  2. Once `publish_sent_at` is set and no media id is known, the only answers are RECONCILE (the
     container reads PUBLISHED), REPORT_UNKNOWN, or POLL (read the status first). Never PUBLISH,
     never a new container, never a re-upload: a second publish is only ever an explicit human act.
  3. A container that reads PUBLISHED is always RECONCILED, never published again.
"""

from dataclasses import dataclass
from typing import Literal

from feedhelm_mcp.services.media import StatusCode

type JobState = Literal[
    "new",
    "uploaded",
    "container_created",
    "processing",
    "publishing",
    "published",
    "verified",
    "done",
    "failed",
    "unknown",
]
type JobKind = Literal[
    "image",
    "carousel",
    "reel_url",
    "reel_file",
    "reel_resumable",
    "image_file",
    "carousel_file",
    "story_url",
    "story_file",
]
type Action = Literal[
    "UPLOAD",
    "CREATE_CHILDREN",
    "CREATE_CONTAINER",
    "POLL",
    "WAIT",
    "REPORT_PROCESSING",
    "PUBLISH",
    "READ_BACK",
    "CLEANUP",
    "RECONCILE",
    "REPORT_UNKNOWN",
    "FAIL",
    "DONE",
]

_FILE_KINDS: frozenset[str] = frozenset({"reel_file", "image_file", "carousel_file", "story_file"})
_CAROUSEL_KINDS: frozenset[str] = frozenset({"carousel", "carousel_file"})
_CONTAINER_STATES: frozenset[str] = frozenset({"container_created", "processing", "publishing", "unknown"})


@dataclass(frozen=True)
class JobSnapshot:
    state: JobState
    kind: JobKind
    child_ids: tuple[str, ...]
    expected_children: int
    container_id: str | None
    object_key: str | None
    publish_sent_at: float | None
    media_id: str | None
    cleanup_wanted: bool


def _after_publish_sent(status: StatusCode | None) -> Action:
    if status is None:
        return "POLL"
    return "RECONCILE" if status == "PUBLISHED" else "REPORT_UNKNOWN"


def _with_container(snapshot: JobSnapshot, status: StatusCode | None, budget_left: float) -> Action:
    if status is None:
        return "POLL"
    if status == "PUBLISHED":
        return "RECONCILE"
    if status in ("ERROR", "EXPIRED"):
        return "FAIL"
    if status == "FINISHED":
        return "PUBLISH" if snapshot.publish_sent_at is None else "REPORT_UNKNOWN"
    return "WAIT" if budget_left > 0 else "REPORT_PROCESSING"


def _before_container(snapshot: JobSnapshot) -> Action:
    if snapshot.kind in _FILE_KINDS and snapshot.state == "new":
        return "UPLOAD"
    if snapshot.kind in _CAROUSEL_KINDS and len(snapshot.child_ids) < snapshot.expected_children:
        return "CREATE_CHILDREN"
    return "CREATE_CONTAINER"


def _after_verified(snapshot: JobSnapshot) -> Action:
    return "CLEANUP" if snapshot.cleanup_wanted and snapshot.object_key else "DONE"


def next_action(snapshot: JobSnapshot, container_status: StatusCode | None, *, budget_left: float) -> Action:
    if snapshot.state == "done":
        return "DONE"
    if snapshot.state == "failed":
        return "FAIL"
    if snapshot.publish_sent_at is not None and snapshot.media_id is None:
        return _after_publish_sent(container_status)
    if snapshot.state == "published":
        return "READ_BACK"
    if snapshot.state == "verified":
        return _after_verified(snapshot)
    if snapshot.kind == "reel_resumable" and snapshot.state == "container_created" and snapshot.container_id:
        return "UPLOAD"  # Route B: the container exists first, then the file goes to it
    if snapshot.container_id is not None:
        return _with_container(snapshot, container_status, budget_left)
    if snapshot.state in _CONTAINER_STATES:
        return "REPORT_UNKNOWN"
    if container_status == "PUBLISHED":
        return "RECONCILE"
    return _before_container(snapshot)
