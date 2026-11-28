"""ScheduledGuard: a run-time publish is bound to the content approved at schedule time."""

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import pytest

from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.safety.models import WriteOutcome, WriteRequest
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.scheduling.guard_port import ScheduledGuard
from tests.test_sched_policy import item

ARGS: Mapping[str, Any] = {"caption": "Good morning", "image_url": "https://cdn.example/a.jpg"}
JOB = "a" * 32


class Inner:
    def __init__(self) -> None:
        self.requests: list[WriteRequest] = []
        self.flags: list[dict[str, Any]] = []

    async def run(self, req: WriteRequest, **kw: Any) -> WriteOutcome:
        self.requests.append(req)
        self.flags.append(kw)
        return WriteOutcome(status="done", result_id="m1", message_key="write.done")


def row(taint: bool = False) -> Any:
    base = item("s1")
    return replace(
        base,
        replay_tool="publish_image",
        payload_hash=canonical_hash("publish_image", dict(ARGS)),
        job_id=JOB,
        after_untrusted_read=taint,
    )


def request(tool: str = "publish_image", args: Mapping[str, Any] = ARGS) -> WriteRequest:
    return WriteRequest(tool=tool, capability="publish", args=args)


async def call(guard: ScheduledGuard, req: WriteRequest) -> WriteOutcome:
    return await guard.run(
        req,
        preview=None,  # type: ignore[arg-type]
        execute=None,  # type: ignore[arg-type]
        dry_run=False,
        confirm_token="ignored",
        idempotency_key="sched-s1-1",
    )


async def test_matching_publish_is_delegated_as_scheduled() -> None:
    inner = Inner()
    outcome = await call(ScheduledGuard(inner, row()), request())
    assert outcome.status == "done"
    [sent] = inner.requests
    assert sent.origin == "scheduled" and sent.inherited_untrusted is False
    assert sent.tool == "publish_image" and dict(sent.args) == dict(ARGS)
    assert inner.flags[0]["idempotency_key"] == "sched-s1-1" and inner.flags[0]["dry_run"] is False


async def test_stored_taint_is_passed_on() -> None:
    inner = Inner()
    await call(ScheduledGuard(inner, row(taint=True)), request())
    assert inner.requests[0].inherited_untrusted is True


async def test_one_changed_character_publishes_nothing() -> None:
    inner = Inner()
    with pytest.raises(SafetyProblem) as problem:
        await call(ScheduledGuard(inner, row()), request(args={**ARGS, "caption": "Good morning!"}))
    assert problem.value.key == "sched.content_changed" and inner.requests == []


async def test_continue_publish_must_name_the_stored_job() -> None:
    inner = Inner()
    guard = ScheduledGuard(inner, row())
    await call(guard, request("continue_publish", {"job_id": JOB}))
    assert inner.requests[0].origin == "scheduled"
    with pytest.raises(SafetyProblem) as problem:
        await call(guard, request("continue_publish", {"job_id": "b" * 32}))
    assert problem.value.key == "sched.content_changed" and len(inner.requests) == 1


async def test_no_stored_job_never_matches_continue() -> None:
    inner = Inner()
    guard = ScheduledGuard(inner, replace(row(), job_id=None))
    with pytest.raises(SafetyProblem):
        await call(guard, request("continue_publish", {"job_id": "None"}))
    assert inner.requests == []


@pytest.mark.parametrize("tool", ["publish_reel", "delete_media", "reply_to_comment", ""])
async def test_any_other_tool_is_refused(tool: str) -> None:
    inner = Inner()
    with pytest.raises(SafetyProblem) as problem:
        await call(ScheduledGuard(inner, row()), request(tool))
    assert problem.value.key == "sched.content_changed" and inner.requests == []


async def test_a_request_that_already_claims_scheduled_or_local_is_not_trusted() -> None:
    inner = Inner()
    sneaky = replace(request(), origin="scheduled", local=True, needs_approval=False)
    await call(ScheduledGuard(inner, row()), sneaky)
    [sent] = inner.requests
    assert sent.local is False and sent.needs_approval is True


def test_content_changed_message_in_both_languages() -> None:
    entry = MESSAGES["sched.content_changed"]
    assert entry["en"] and entry["pt-BR"] and entry["en"] != entry["pt-BR"]  # type: ignore[index]
