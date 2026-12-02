"""The shared path of every publish tool: validate, dedupe, guard, executor, result.

Nothing here talks to Meta except through the executor (writes, inside the guard) and plain reads
(quota, status). Every write goes through `guard.run`, so capability, caps, pacing, approval and
audit apply exactly as for any other write tool.
"""

from dataclasses import dataclass, field, replace
from typing import Any

from feedhelm_mcp.config.capabilities import WriteCapability
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.errors import ErrorKind, GraphError
from feedhelm_mcp.graph.models import PublishingLimit
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.publish.captions import caption_problems
from feedhelm_mcp.publish.deps import PublishDeps, Uploader
from feedhelm_mcp.publish.executor import ContainerPlan, PublishExecutor, PublishFailedError, StepReport
from feedhelm_mcp.publish.flow import JobKind
from feedhelm_mcp.publish.jobs import JobRecord, new_job_id
from feedhelm_mcp.publish.public_head import PUBLIC_URL_PROBLEMS
from feedhelm_mcp.publish.urls import check_public_url
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.guard import OUTCOME_UNKNOWN
from feedhelm_mcp.safety.models import Preview, WriteRequest
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError
from feedhelm_mcp.services.account import read_publishing_limit
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.publish_models import PublishResult, from_job, from_outcome, from_report, summarize
from feedhelm_mcp.tools.runtime import ReadRuntime

CAPABILITY: WriteCapability = "publish"
KEY_LIMIT = "fix.publish_limit"
KEY_NOT_RESUMABLE = "publish.job_not_resumable"
RECENT_JOBS = 10


@dataclass(frozen=True)
class PublishRequest:
    tool: str
    kind: JobKind
    args: dict[str, Any]
    urls: tuple[str, ...]
    caption: str
    plan: ContainerPlan
    expected_children: int = 0
    preview_fields: dict[str, Any] = field(default_factory=dict)
    uploader: Uploader | None = None  # local-file Reels only: built per job, holds the file
    cover_url: str | None = None  # a Reel cover link: checked like the media links, named in its refusal


@dataclass
class _Capture:
    job_id: str
    report: StepReport | None = None


def _limit_error() -> GraphError:
    return GraphError(kind=ErrorKind.PUBLISH_LIMIT, hint_key=KEY_LIMIT, local=True)


class PublishService:
    def __init__(self, rt: ReadRuntime, guard: GuardPort, settings: Settings, deps: PublishDeps) -> None:
        self._rt = rt
        self._guard = guard
        self._settings = settings
        self._deps = deps

    def _executor(self, uploader: Uploader | None = None) -> PublishExecutor:
        deps = self._deps if uploader is None else replace(self._deps, uploader=uploader)
        return PublishExecutor(self._settings, deps, self._rt.reader(), self._rt.require_ig_user_id())

    # -- validation, quota, dedupe ----------------------------------------------------------

    async def validate(self, request: PublishRequest) -> None:
        problems = caption_problems(request.caption)
        if problems:
            raise ToolProblem(problems[0])
        for position, url in enumerate(request.urls, start=1):
            verdict = await check_public_url(url, self._deps.resolver)
            if verdict.ok:
                continue
            key = verdict.problem_key or "publish.url_unresolvable"
            if len(request.urls) == 1:
                raise ToolProblem(key)
            raise ToolProblem("publish.item_problem", position=position, reason=t(key, self._rt.lang))
        if request.cover_url is not None:
            verdict = await check_public_url(request.cover_url, self._deps.resolver)
            if not verdict.ok:
                reason = t(verdict.problem_key or "publish.url_unresolvable", self._rt.lang)
                raise ToolProblem("publish.cover_problem", reason=reason)

    async def _quota(self, reader: ReadOnlyGraph) -> PublishingLimit | None:
        try:
            return await read_publishing_limit(reader, self._rt.require_ig_user_id())
        except GraphError:
            return None  # the limit is advice; Meta enforces it anyway

    async def _refuse_when_full(self) -> None:
        limit = await self._quota(self._rt.reader())
        if (
            limit is not None
            and limit.quota_total is not None
            and (limit.quota_usage or 0) >= limit.quota_total
        ):
            raise _limit_error()

    def _dedupe_hash(self, request: PublishRequest, idempotency_key: str | None) -> str:
        return canonical_hash(request.tool, {**request.args, "dedupe_key": idempotency_key})

    # -- a new publish ----------------------------------------------------------------------

    async def run(
        self,
        request: PublishRequest,
        *,
        dry_run: bool,
        confirm_token: str | None,
        idempotency_key: str | None,
        job_id: str | None = None,
    ) -> PublishResult:
        await self.validate(request)
        digest = self._dedupe_hash(request, idempotency_key)
        store = self._deps.jobs.store()
        if not dry_run:
            existing = store.find_open_by_hash(digest, self._settings.idempotency_window_seconds)
            if existing is not None:
                return from_job(existing, self._rt.lang, status="duplicate")
            await self._refuse_when_full()
        capture = _Capture(job_id=job_id or new_job_id())
        try:
            outcome = await self._guard.run(
                WriteRequest(tool=request.tool, capability=CAPABILITY, args=request.args),
                preview=self._preview(request),
                execute=self._execute(request, digest, capture),
                dry_run=dry_run,
                confirm_token=confirm_token,
                idempotency_key=idempotency_key or f"job-{capture.job_id}",
            )
        except PublishFailedError as exc:
            return PublishResult(
                status="failed",
                message=self._failure_text(request, exc.hint_key, capture.job_id),
                job_id=capture.job_id,
            )
        except SafetyProblem as exc:
            if exc.key != OUTCOME_UNKNOWN:
                raise
            return PublishResult(
                status="unknown", message=t("publish.unknown_outcome", self._rt.lang), job_id=capture.job_id
            )
        return from_outcome(outcome, self._rt.lang, capture.report)

    def _failure_text(self, request: PublishRequest, key: str, job_id: str) -> str:
        """The plain failure text; a local-file job that left a file behind also says so."""
        text = t(key, self._rt.lang)
        if request.kind not in ("reel_file", "image_file", "carousel_file", "story_file"):
            return text
        job = self._deps.jobs.store().get(job_id)
        if key in PUBLIC_URL_PROBLEMS or (job is not None and job.object_key is not None):
            return f"{text} {t('publish.bucket_leftover_note', self._rt.lang)}"
        return text

    def _preview(self, request: PublishRequest) -> Any:
        async def preview(reader: ReadOnlyGraph) -> Preview:
            limit = await self._quota(reader)
            fields = {
                **request.preview_fields,
                "caption_chars": len(request.caption),
                "quota_used": None if limit is None else limit.quota_usage,
                "quota_total": None if limit is None else limit.quota_total,
                "approval_mode": self._settings.approval_mode,
            }
            return Preview(summary_key="write.dry_run", fields=fields, would_change=True)

        return preview

    def _execute(self, request: PublishRequest, digest: str, capture: _Capture) -> Any:
        async def execute(writer: GraphWriter) -> str:
            store = self._deps.jobs.store()
            store.create(capture.job_id, request.tool, request.kind, digest, request.expected_children)
            report = await self._executor(request.uploader).advance(capture.job_id, writer, request.plan)
            capture.report = report
            return self._result_id(report, capture.job_id)

        return execute

    @staticmethod
    def _result_id(report: StepReport, job_id: str) -> str:
        if report.state == "failed":
            raise PublishFailedError(report.error_key or "fix.unknown")
        if report.state == "unknown":
            raise AmbiguousWriteError
        return report.media_id or report.container_id or job_id

    # -- continue_publish -------------------------------------------------------------------

    async def list_recent(self) -> PublishResult:
        jobs = self._deps.jobs.store().list_recent(RECENT_JOBS)
        return PublishResult(
            status="done",
            message=t("publish.jobs_listed", self._rt.lang, count=len(jobs)),
            jobs=[summarize(job) for job in jobs],
        )

    async def resume(
        self, job_id: str, *, dry_run: bool, confirm_token: str | None, idempotency_key: str | None
    ) -> PublishResult:
        store = self._deps.jobs.store()
        job = store.get(job_id)
        if job is None:
            raise ToolProblem("publish.job_not_found")
        if job.state in ("verified", "done", "failed"):
            return from_job(job, self._rt.lang, status="duplicate")
        if job.container_id is None:
            store.mark_failed(job_id, KEY_NOT_RESUMABLE)
            return PublishResult(status="failed", message=t(KEY_NOT_RESUMABLE, self._rt.lang), job_id=job_id)
        if dry_run:
            return await self._guarded_continue(job, dry_run=True, confirm_token=None, idempotency_key=None)
        report = await self._executor().advance(job_id, None, None)  # reads only
        if not report.ready:
            return from_report(report, self._rt.lang)
        return await self._guarded_continue(
            job, dry_run=False, confirm_token=confirm_token, idempotency_key=idempotency_key
        )

    async def _guarded_continue(
        self, job: JobRecord, *, dry_run: bool, confirm_token: str | None, idempotency_key: str | None
    ) -> PublishResult:
        capture = _Capture(job_id=job.job_id)

        async def preview(reader: ReadOnlyGraph) -> Preview:
            return Preview(
                summary_key="write.dry_run",
                fields={
                    "job_id": job.job_id,
                    "state": job.state,
                    "approval_mode": self._settings.approval_mode,
                },
                would_change=job.publish_sent_at is None,
            )

        async def execute(writer: GraphWriter) -> str:
            report = await self._executor().advance(job.job_id, writer, None)
            capture.report = report
            return self._result_id(report, job.job_id)

        try:
            outcome = await self._guard.run(
                WriteRequest(tool="continue_publish", capability=CAPABILITY, args={"job_id": job.job_id}),
                preview=preview,
                execute=execute,
                dry_run=dry_run,
                confirm_token=confirm_token,
                idempotency_key=idempotency_key or f"continue-{job.job_id}",
            )
        except PublishFailedError as exc:
            return PublishResult(status="failed", message=t(exc.hint_key, self._rt.lang), job_id=job.job_id)
        except SafetyProblem as exc:
            if exc.key != OUTCOME_UNKNOWN:
                raise
            return PublishResult(
                status="unknown", message=t("publish.unknown_outcome", self._rt.lang), job_id=job.job_id
            )
        return from_outcome(outcome, self._rt.lang, capture.report)
