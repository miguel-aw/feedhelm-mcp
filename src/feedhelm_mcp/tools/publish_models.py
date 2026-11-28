"""What the publish tools return: plain facts and localized messages, never remote text."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from feedhelm_mcp.i18n.catalog import MESSAGES, Lang, t
from feedhelm_mcp.publish.builder import ALT_TEXT_MAX_CHARS as ALT_MAX_CHARS
from feedhelm_mcp.publish.executor import StepReport
from feedhelm_mcp.publish.jobs import JobRecord
from feedhelm_mcp.publish.urls import MAX_URL_CHARS
from feedhelm_mcp.safety.models import Preview, WriteOutcome


class CarouselItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: Annotated[str, Field(min_length=1, max_length=MAX_URL_CHARS, description="Public https link")]
    kind: Literal["image", "video"] = "image"
    alt_text: Annotated[
        str | None, Field(default=None, max_length=ALT_MAX_CHARS, description="Images only")
    ] = None


type Status = Literal["done", "processing", "dry_run", "approval_required", "duplicate", "unknown", "failed"]


class JobSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str
    kind: str
    state: str
    media_id: str | None = None
    created_at: str


class PublishResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Status
    message: str
    job_id: str | None = None
    media_id: str | None = None
    container_id: str | None = None
    permalink: str | None = None
    ai_label: str | None = None
    caption_attached: str | None = None
    product_check: str | None = None
    config_issue: str | None = None
    warnings: list[str] = Field(default_factory=list)
    preview: Preview | None = None
    pending_id: str | None = None
    jobs: list[JobSummary] = Field(default_factory=list)


_DONE_STATES = frozenset({"published", "verified", "done"})


def _ai(value: bool | None) -> str:
    return "not_returned" if value is None else ("true" if value else "false")


def _caption(value: bool | None) -> str:
    return "not_checkable" if value is None else ("yes" if value else "no")


def failure_text(key: str | None, lang: Lang) -> str:
    return t(key if key in MESSAGES else "fix.unknown", lang)


def from_report(report: StepReport, lang: Lang) -> PublishResult:
    """The result of an executor run that ended in a normal return."""
    base: dict[str, Any] = {
        "job_id": report.job_id,
        "media_id": report.media_id,
        "container_id": report.container_id,
        "config_issue": report.config_issue,
    }
    if report.state == "failed":
        return PublishResult(status="failed", message=failure_text(report.error_key, lang), **base)
    if report.state == "unknown":
        return PublishResult(status="unknown", message=t("publish.unknown_outcome", lang), **base)
    if report.processing or report.ready or report.state not in _DONE_STATES:
        key = "publish.continue_waiting" if report.ready else "publish.processing"
        return PublishResult(status="processing", message=t(key, lang), **base)
    verdict = report.verification
    return PublishResult(
        status="done",
        message=t("publish.done", lang),
        permalink=None if verdict is None else verdict.permalink,
        ai_label=None if verdict is None else verdict.ai_label,
        caption_attached=None if verdict is None else verdict.caption_attached,
        product_check=None
        if verdict is None or verdict.product_check == "not_applicable"
        else verdict.product_check,
        warnings=[t(key, lang) for key in (() if verdict is None else verdict.warnings) + report.warnings],
        **base,
    )


def from_job(job: JobRecord, lang: Lang, *, status: Status) -> PublishResult:
    """A stored job shown back to the person (a repeated request, or continue_publish on a finished job)."""
    finished = job.state in ("verified", "done")
    if job.state == "failed":
        status, message = "failed", failure_text(job.error_kind, lang)
    elif job.state == "unknown":
        status, message = "unknown", t("publish.unknown_outcome", lang)
    elif job.state in _DONE_STATES:
        message = t("publish.already_done", lang)
    else:
        message = t("publish.duplicate_job", lang, state=job.state)
    return PublishResult(
        status=status,
        message=message,
        job_id=job.job_id,
        media_id=job.media_id,
        container_id=job.container_id,
        config_issue=job.config_issue,
        ai_label=_ai(job.ai_read_back) if finished else None,
        caption_attached=_caption(job.caption_attached) if finished else None,
    )


def from_outcome(outcome: WriteOutcome, lang: Lang, report: StepReport | None) -> PublishResult:
    """Combine the guard's outcome with what the executor reported."""
    if outcome.status == "done" and report is not None:
        return from_report(report, lang)
    status: Status = outcome.status
    return PublishResult(
        status=status,
        message=t(outcome.message_key, lang, **outcome.message_fields),
        preview=outcome.preview,
        pending_id=outcome.pending_id,
    )


def summarize(job: JobRecord) -> JobSummary:
    created = datetime.fromtimestamp(job.created_at, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return JobSummary(
        job_id=job.job_id, kind=job.kind, state=job.state, media_id=job.media_id, created_at=created
    )
