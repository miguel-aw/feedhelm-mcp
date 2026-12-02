"""The shell that runs the step machine against Meta: create, poll, shielded publish, read back.

Loop: read the persisted row, ask `flow.next_action`, do that one step, persist the result, repeat.
Every remote id is written to the row BEFORE the next call, so a crash or a cancelled client call
resumes from the row. `media_publish` is sent at most once per job: it runs inside one shielded
cancel scope (intent persisted, one POST, result persisted), and any error that leaves its outcome
in doubt is recorded as `unknown` and never retried.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Final

import anyio

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.client import GraphResponse
from feedhelm_mcp.graph.errors import (
    HINT_UNKNOWN,
    ErrorKind,
    GraphError,
    GraphTransportError,
    GraphUsageError,
    classify,
)
from feedhelm_mcp.publish.builder import ContainerParams, carousel_params
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.publish.extras_errors import rejection_key, reworded
from feedhelm_mcp.publish.flow import Action, JobKind, JobState, next_action
from feedhelm_mcp.publish.jobs import JobRecord, PublishJobs
from feedhelm_mcp.publish.readback import Verification, read_back, read_back_story
from feedhelm_mcp.publish.reconcile import RECONCILE_SKEW_SECONDS, reconcile
from feedhelm_mcp.safety.facade import GraphWriter
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError
from feedhelm_mcp.services.media import ContainerStatus, get_container_status
from feedhelm_mcp.services.reader import GraphReader

OUTCOME_UNKNOWN_KEY: Final = "write.outcome_unknown"
KEY_CONTAINER_EXPIRED: Final = "fix.publish_container_expired"
KEY_UPLOAD_FAILED: Final = "fix.publish_upload_failed"
KEY_UPLOAD_UNAVAILABLE: Final = "fix.publish_upload_unavailable"
KEY_CHILDREN_NOT_READY: Final = "fix.publish_children_not_ready"
CONTAINER_GONE_SUBCODE: Final = 2207008
KIND_PUBLISH_AMBIGUOUS: Final = "publish_ambiguous"
KEY_FILE_KEPT: Final = "publish.bucket_file_kept"
KEY_RESUMABLE_UNVERIFIED: Final = "publish.resumable_unverified"


class PublishFailedError(GraphError):
    """A job ended definitively (container error, expiry, upload unavailable). Carries a catalog key."""

    def __init__(self, key: str) -> None:
        super().__init__(kind=ErrorKind.MEDIA_INVALID, hint_key=key, local=True)


@dataclass(frozen=True)
class ContainerPlan:
    """What to create for a job. Held in memory only: captions are never stored in the job row."""

    kind: JobKind
    params: ContainerParams | None = None
    children: tuple[ContainerParams, ...] = ()
    caption: str = ""
    ai: bool = False
    parent_extras: ContainerParams = field(default_factory=dict)  # carousel parent only


@dataclass(frozen=True)
class StepReport:
    state: JobState
    job_id: str
    container_id: str | None
    media_id: str | None
    config_issue: str | None
    error_key: str | None
    processing: bool
    verification: Verification | None = None
    ready: bool = False  # container FINISHED and nothing sent: a publish needs a writer
    warnings: tuple[str, ...] = ()  # catalog keys (bucket cleanup notes)


@dataclass
class _Run:
    job_id: str
    writer: GraphWriter | None
    plan: ContainerPlan | None
    started: float
    status: ContainerStatus | None = None
    polled: bool = False
    verification: Verification | None = None
    warnings: list[str] = field(default_factory=list)


def _id_of(response: GraphResponse) -> str:
    value = response.data.get("id")
    if not isinstance(value, str | int) or not str(value):
        raise GraphUsageError("Meta did not return an id")
    return str(value)


def _status_failure_key(status: ContainerStatus | None) -> str:
    if status is not None and status.status_code == "EXPIRED":
        return KEY_CONTAINER_EXPIRED
    if status is not None and status.error_subcode is not None:
        hint = classify(None, None, status.error_subcode)[1]
        if hint != HINT_UNKNOWN:
            return hint
    return KEY_UPLOAD_FAILED


def _publish_outcome_in_doubt(exc: BaseException) -> bool:
    """True when media_publish may have reached Meta (so it must never be sent again)."""
    if isinstance(exc, GraphUsageError):
        return False  # refused before any request left
    if isinstance(exc, GraphTransportError):
        return exc.outcome_unknown
    if not isinstance(exc, GraphError):
        return True
    return exc.kind in (ErrorKind.TRANSIENT, ErrorKind.PUBLISH_FAILED) or (
        exc.http_status is not None and exc.http_status >= 500
    )


class PublishExecutor:
    def __init__(self, settings: Settings, deps: PublishDeps, reader: GraphReader, ig_user_id: str) -> None:
        self._settings = settings
        self._deps = deps
        self._reader = reader
        self._ig = ig_user_id

    @property
    def _jobs(self) -> PublishJobs:
        return self._deps.jobs.store()

    async def advance(
        self, job_id: str, writer: GraphWriter | None, plan: ContainerPlan | None
    ) -> StepReport:
        """Run the job as far as it can go inside the inline budget and say where it stands."""
        run = _Run(job_id, writer, plan, self._deps.monotonic())
        handlers = self._handlers()
        while True:
            job = self._must_get(job_id)
            code = run.status.status_code if run.status is not None else None
            wanted = self._settings.media_delete_after_publish
            action = next_action(
                replace(job, cleanup_wanted=wanted), code, budget_left=self._budget_left(run)
            )
            report = await handlers[action](job, run)
            if report is not None:
                return report

    def _handlers(self) -> dict[Action, Callable[[JobRecord, _Run], Awaitable[StepReport | None]]]:
        return {
            "UPLOAD": self._upload,
            "CREATE_CHILDREN": self._create_child,
            "CREATE_CONTAINER": self._create_container,
            "POLL": self._poll,
            "WAIT": self._wait,
            "REPORT_PROCESSING": self._report_processing,
            "PUBLISH": self._publish,
            "READ_BACK": self._read_back,
            "CLEANUP": self._cleanup,
            "RECONCILE": self._reconcile,
            "REPORT_UNKNOWN": self._report_unknown,
            "FAIL": self._fail,
            "DONE": self._done,
        }

    def _must_get(self, job_id: str) -> JobRecord:
        job = self._jobs.get(job_id)
        if job is None:
            raise ValueError("unknown job")
        return job

    def _budget_left(self, run: _Run) -> float:
        return self._settings.publish_inline_budget_seconds - (self._deps.monotonic() - run.started)

    def _report(
        self, run: _Run, *, processing: bool = False, error_key: str | None = None, ready: bool = False
    ) -> StepReport:
        job = self._must_get(run.job_id)
        return StepReport(
            state=job.state,
            job_id=job.job_id,
            container_id=job.container_id,
            media_id=job.media_id,
            config_issue=job.config_issue,
            error_key=error_key,
            processing=processing,
            verification=run.verification,
            ready=ready,
            warnings=(*run.warnings, *((KEY_RESUMABLE_UNVERIFIED,) if job.kind == "reel_resumable" else ())),
        )

    def _writer(self, run: _Run) -> GraphWriter:
        if run.writer is None:
            raise GraphUsageError("this step needs a writer and none was given")
        return run.writer

    def _plan(self, run: _Run) -> ContainerPlan:
        if run.plan is None:
            raise GraphUsageError("this step needs the container plan and none was given")
        return run.plan

    # -- creating containers (never retried; a definite Graph refusal fails the job) ----------

    async def _create_post(self, run: _Run, data: ContainerParams) -> str:
        try:
            response = await self._writer(run).post(self._ig, "media", data=data, account_key=self._ig)
            return _id_of(response)
        except GraphError as exc:
            key = rejection_key(exc, data)
            self._jobs.mark_failed(run.job_id, key or exc.hint_key)
            if key is not None:
                raise reworded(exc, key) from exc
            raise

    async def _upload(self, job: JobRecord, run: _Run) -> StepReport | None:
        uploader = self._deps.uploader
        if uploader is None:
            self._jobs.mark_failed(run.job_id, KEY_UPLOAD_UNAVAILABLE)
            return self._report(run, error_key=KEY_UPLOAD_UNAVAILABLE)
        try:
            result = await uploader(job)
        except PublishFailedError as exc:
            key = exc.hint_key
        except SafetyProblem as exc:
            key = exc.key
        else:
            if job.kind == "reel_resumable":
                self._jobs.mark_resumable_uploaded(run.job_id)  # no bucket object exists to clean up
            else:
                self._jobs.mark_uploaded(run.job_id, result.object_key, result.public_url_masked)
            return None
        self._jobs.mark_failed(run.job_id, key)
        return self._report(run, error_key=key)

    async def _create_child(self, job: JobRecord, run: _Run) -> StepReport | None:
        plan = self._plan(run)
        child = await self._create_post(run, plan.children[len(job.child_ids)])
        self._jobs.add_child(run.job_id, child)
        return None

    async def _create_container(self, job: JobRecord, run: _Run) -> StepReport | None:
        plan = self._plan(run)
        if job.kind in ("carousel", "carousel_file"):
            waiting = await self._wait_for_video_children(job, run, plan)
            if waiting is not None:
                return waiting
            data = carousel_params(list(job.child_ids), plan.caption, ai=plan.ai, extras=plan.parent_extras)
        else:
            if plan.params is None:
                raise GraphUsageError("the plan has no container parameters")
            data = plan.params
        container = await self._create_post(run, data)
        self._jobs.set_container(run.job_id, container)
        return None

    async def _wait_for_video_children(
        self, job: JobRecord, run: _Run, plan: ContainerPlan
    ) -> StepReport | None:
        """A carousel parent needs every video child FINISHED first. Reads only."""
        videos = [
            cid for cid, params in zip(job.child_ids, plan.children, strict=False) if "video_url" in params
        ]
        for child_id in videos:
            while True:
                status = await get_container_status(self._reader, child_id, self._ig)
                if status.status_code == "FINISHED":
                    break
                if status.status_code in ("ERROR", "EXPIRED"):
                    key = _status_failure_key(status)
                    self._jobs.mark_failed(run.job_id, key)
                    return self._report(run, error_key=key)
                if self._budget_left(run) <= 0:
                    return self._report(run, processing=True, error_key=KEY_CHILDREN_NOT_READY)
                await self._deps.sleep(self._settings.publish_poll_interval_seconds)
        return None

    # -- polling ---------------------------------------------------------------------------

    async def _poll(self, job: JobRecord, run: _Run) -> StepReport | None:
        if job.container_id is None:
            return await self._report_unknown(job, run)
        if not run.polled and job.state in ("container_created", "uploaded"):
            await self._deps.sleep(self._settings.publish_first_poll_seconds)
        run.polled = True
        run.status = await get_container_status(self._reader, job.container_id, self._ig)
        if run.status.status_code in ("IN_PROGRESS", "UNKNOWN") and job.state in (
            "container_created",
            "uploaded",
        ):
            self._jobs.mark_processing(run.job_id)
        return None

    async def _wait(self, job: JobRecord, run: _Run) -> StepReport | None:
        await self._deps.sleep(self._settings.publish_poll_interval_seconds)
        run.status = None
        return None

    async def _report_processing(self, job: JobRecord, run: _Run) -> StepReport | None:
        return self._report(run, processing=True)

    # -- publishing (the one place media_publish is sent) ----------------------------------

    async def _publish(self, job: JobRecord, run: _Run) -> StepReport | None:
        if job.container_id is None:
            raise GraphUsageError("a job without a container cannot be published")
        if run.writer is None:
            return self._report(run, ready=True)  # reads only: the caller publishes through the guard
        writer = run.writer
        with anyio.CancelScope(shield=True):
            failure = await self._send_publish(job, writer)
        if failure is None:
            return None
        return await self._after_publish_failure(job, run, failure)

    async def _send_publish(self, job: JobRecord, writer: GraphWriter) -> BaseException | None:
        """Intent persisted, one POST, result persisted. Returns the error instead of raising so
        the caller handles it outside the shield; nothing here ever sends a second request."""
        self._jobs.mark_publish_sent(job.job_id)
        try:
            response = await writer.post(
                self._ig, "media_publish", data={"creation_id": str(job.container_id)}, account_key=self._ig
            )
            issue = response.data.get("config_issue")
            self._jobs.mark_published(job.job_id, _id_of(response), issue if isinstance(issue, str) else None)
        except Exception as exc:
            if _publish_outcome_in_doubt(exc):
                self._jobs.mark_unknown(job.job_id, KIND_PUBLISH_AMBIGUOUS)
            return exc
        return None

    async def _after_publish_failure(
        self, job: JobRecord, run: _Run, failure: BaseException
    ) -> StepReport | None:
        if isinstance(failure, GraphError) and failure.subcode == CONTAINER_GONE_SUBCODE:
            return await self._container_gone(job, run)
        if _publish_outcome_in_doubt(failure):
            return await self._ambiguous(job, run, failure)
        key = failure.hint_key if isinstance(failure, GraphError) else "unexpected"
        self._jobs.mark_failed(job.job_id, key)
        raise failure

    async def _container_gone(self, job: JobRecord, run: _Run) -> StepReport | None:
        """Error 2207008: read the container. Never publish again."""
        status = await get_container_status(self._reader, str(job.container_id), self._ig)
        if status.status_code in ("EXPIRED", "ERROR"):
            self._jobs.mark_failed(job.job_id, KEY_CONTAINER_EXPIRED)
            return self._report(run, error_key=KEY_CONTAINER_EXPIRED)
        if status.status_code == "PUBLISHED":
            found = await self._try_reconcile(self._must_get(job.job_id))
            if found is not None:
                self._jobs.mark_published(job.job_id, found, None)
                return None
        self._jobs.mark_unknown(job.job_id, KIND_PUBLISH_AMBIGUOUS)
        raise AmbiguousWriteError

    async def _ambiguous(self, job: JobRecord, run: _Run, failure: BaseException) -> StepReport | None:
        """Wait for Meta to settle, then look once. Found: carry on. Not found: say unknown."""
        settle = self._settings.publish_settle_seconds
        if self._budget_left(run) > settle:
            await self._deps.sleep(settle)
            found = await self._try_reconcile(self._must_get(job.job_id))
            if found is not None:
                self._jobs.mark_published(job.job_id, found, None)
                return None
        raise AmbiguousWriteError from failure

    async def _try_reconcile(self, job: JobRecord) -> str | None:
        try:
            return await reconcile(self._reader, job, self._ig, RECONCILE_SKEW_SECONDS)
        except GraphError:
            return None  # cannot tell: the honest answer is "unknown", never a guess

    # -- the rest of the machine -----------------------------------------------------------

    async def _read_back(self, job: JobRecord, run: _Run) -> StepReport | None:
        sent = run.plan.caption if run.plan is not None else None
        if job.kind in ("story_url", "story_file"):
            verdict = await read_back_story(
                self._reader, str(job.media_id), self._settings.graph_host, account_key=self._ig
            )
        else:
            verdict = await read_back(
                self._reader,
                str(job.media_id),
                self._settings.graph_host,
                sent,
                job.config_issue,
                account_key=self._ig,
                expected_product="REELS" if job.kind in ("reel_url", "reel_file", "reel_resumable") else None,
            )
        run.verification = verdict
        self._jobs.mark_verified(
            job.job_id,
            {"true": True, "false": False}.get(verdict.ai_label),
            {"yes": True, "no": False}.get(verdict.caption_attached),
        )
        return None

    async def _cleanup(self, job: JobRecord, run: _Run) -> StepReport | None:
        if self._deps.cleanup is not None:
            try:
                await self._deps.cleanup(job)  # one attempt: the post is live, a leftover file is not fatal
            except SafetyProblem as exc:
                run.warnings.append(exc.key)
        self._jobs.mark_done(job.job_id)
        return None

    async def _reconcile(self, job: JobRecord, run: _Run) -> StepReport | None:
        found = await self._try_reconcile(job)
        if found is None:
            return await self._report_unknown(job, run)
        if job.publish_sent_at is None:
            self._jobs.mark_publish_sent(job.job_id)  # published elsewhere: record it, send nothing
        self._jobs.mark_published(job.job_id, found, None)
        return None

    async def _report_unknown(self, job: JobRecord, run: _Run) -> StepReport | None:
        if job.state != "unknown":
            self._jobs.mark_unknown(job.job_id, KIND_PUBLISH_AMBIGUOUS)
        return self._report(run, error_key=OUTCOME_UNKNOWN_KEY)

    async def _fail(self, job: JobRecord, run: _Run) -> StepReport | None:
        if job.state == "failed":
            return self._report(run, error_key=job.error_kind)
        key = _status_failure_key(run.status)
        self._jobs.mark_failed(job.job_id, key)
        return self._report(run, error_key=key)

    async def _done(self, job: JobRecord, run: _Run) -> StepReport | None:
        if job.state != "done":
            if job.object_key is not None and not self._settings.media_delete_after_publish:
                run.warnings.append(KEY_FILE_KEPT)
            self._jobs.mark_done(job.job_id)
        return self._report(run)
