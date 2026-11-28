"""PublishService.run takes an optional job id so a caller can persist it before any Meta call."""

from pathlib import Path

import respx

from feedhelm_mcp.safety.models import WriteOutcome, WriteRequest
from feedhelm_mcp.safety.wiring import ExecuteFn, PreviewFn
from feedhelm_mcp.tools.publish_requests import build_image_request
from feedhelm_mcp.tools.publish_run import PublishService
from tests.fakes.publish_graph import create_route, publish_route, quota_route, readback_route, status_route
from tests.fakes.publish_rig import PublishRig, publish_rig

URL = "https://media.example.test/a.jpg"
ARGS = {"image_url": URL, "caption": "Hello", "is_ai_generated": True, "alt_text": None}
CID = "17910000001"
MID = "17920000001"
CHOSEN = "a" * 32


class PassGuard:
    """Runs execute straight away: this test is about the job id, not the guard."""

    def __init__(self, rig: PublishRig) -> None:
        self._rig = rig

    async def run(
        self,
        req: WriteRequest,
        *,
        preview: PreviewFn,
        execute: ExecuteFn,
        dry_run: bool,
        confirm_token: str | None,
        idempotency_key: str | None,
    ) -> WriteOutcome:
        result_id = await execute(self._rig.writer)
        return WriteOutcome(status="done", result_id=result_id, message_key="write.done")


def _happy(router: respx.MockRouter) -> None:
    quota_route(router)
    create_route(router, [CID])
    status_route(router, CID, [("FINISHED", None)])
    publish_route(router, MID)
    readback_route(router, MID, caption="Hello")


async def test_run_creates_the_job_row_with_the_chosen_id(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    async with publish_rig(tmp_path, canary) as rig:
        service = PublishService(rig.rt, PassGuard(rig), rig.settings, rig.deps)
        result = await service.run(
            build_image_request(ARGS), dry_run=False, confirm_token=None, idempotency_key=None, job_id=CHOSEN
        )
        job = rig.jobs.get(CHOSEN)
        assert job is not None and job.tool == "publish_image"
        assert result.status == "done"


async def test_run_without_a_job_id_makes_a_new_one(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    async with publish_rig(tmp_path, canary) as rig:
        service = PublishService(rig.rt, PassGuard(rig), rig.settings, rig.deps)
        await service.run(build_image_request(ARGS), dry_run=False, confirm_token=None, idempotency_key=None)
        recent = rig.jobs.list_recent(5)
        assert len(recent) == 1 and recent[0].job_id != CHOSEN


async def test_a_dedupe_hit_returns_the_existing_job_and_not_the_chosen_id(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    async with publish_rig(tmp_path, canary) as rig:
        request = build_image_request(ARGS)
        service = PublishService(rig.rt, PassGuard(rig), rig.settings, rig.deps)
        digest = service._dedupe_hash(request, None)
        rig.jobs.create("b" * 32, request.tool, request.kind, digest, 0)
        result = await service.run(
            request, dry_run=False, confirm_token=None, idempotency_key=None, job_id=CHOSEN
        )
        assert result.status == "duplicate"
        assert rig.jobs.get(CHOSEN) is None
