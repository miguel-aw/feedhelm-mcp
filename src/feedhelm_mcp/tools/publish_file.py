"""publish_reel_file: a Reel from a video file on the person's own computer, through their own bucket.

The tool is a thin shell: bucket and file checks, one PublishService call. The model supplies a
path and words; it never sees file bytes, bucket values or the public URL. The request arguments
(and so the audit entry and the approval hash) hold the file's hash, size and extension only.
"""

from typing import Annotated

from pydantic import Field

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.publish.builder import reel_params, resumable_reel_params
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.publish.extras import with_extras
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.publish.file_upload import CoverSource, make_file_uploader, make_resumable_uploader
from feedhelm_mcp.publish.flow import JobKind
from feedhelm_mcp.publish.local_file import LocalVideo
from feedhelm_mcp.publish.sizes import format_size
from feedhelm_mcp.redact.redactor import REDACTED
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.tools.descriptions import describe
from feedhelm_mcp.tools.image_intake import intake_image_files
from feedhelm_mcp.tools.inputs import ConfirmToken, DryRun, IdemKey
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.publish import AiFlag, Caption, publish_tool_spec
from feedhelm_mcp.tools.publish_extras import (
    Collaborators,
    CoverUrl,
    LocationId,
    PaidPartnership,
    SponsorIds,
    TrialGraduation,
    UserTags,
    attach_extras,
    build_extras,
)
from feedhelm_mcp.tools.publish_models import PublishResult
from feedhelm_mcp.tools.publish_requests import build_reel_file_request
from feedhelm_mcp.tools.publish_run import PublishService
from feedhelm_mcp.tools.reel_intake import intake_reel_file
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec

MAX_PATH_CHARS = 1024
RANDOM_NAME = "<random name chosen at upload>"

FILE_DESCRIPTION = describe(
    "Publishes a Reel from a video file (.mp4 or .mov) on the person's own computer. The file must "
    "be inside their home folder or a folder they allowed in settings. The server uploads it to the "
    "person's own storage bucket and publishes it; you never see the file or the bucket values. "
    "Always set is_ai_generated honestly. Use dry_run first: it shows the video facts and the "
    "destination and uploads nothing. A direct upload route without a bucket (Route B) exists but is "
    "EXPERIMENTAL and UNVERIFIED: it is off unless the person enabled it in the settings. "
    "Optional [EXPERIMENTAL] settings (a cover picture from a file or a link, people tags, place, "
    "collaborators, trial Reel, partnership label) appear in the dry run in plain words; collaborator "
    "invitations go to other people. "
    "If the answer is 'processing', do not call this again: use "
    "continue_publish with the job id. If the answer is 'unknown', do not publish again before the "
    "person checks Instagram.",
    write=True,
    untrusted=True,
)

FilePath = Annotated[
    str,
    Field(
        min_length=1, max_length=MAX_PATH_CHARS, description="Path of the video file on the person's computer"
    ),
]


CoverFilePath = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAX_PATH_CHARS,
        description="[EXPERIMENTAL] Path of a JPEG file on the person's computer, typed by the person, "
        "used as the Reel cover; it goes through the person's own bucket",
    ),
]


def _aspect(video: LocalVideo) -> str:
    width, height = video.facts.width, video.facts.height
    if not (width and height):
        return "unknown"
    return "9:16" if abs(width / height - 9 / 16) <= 0.02 else f"{width}:{height}"


def video_facts(video: LocalVideo, lang: Lang) -> dict[str, object]:
    facts = video.facts
    return {
        "duration_s": None if facts.duration_s is None else round(facts.duration_s, 1),
        "size": format_size(video.size),
        "width": facts.width,
        "height": facts.height,
        "fps": None if facts.fps is None else round(facts.fps, 2),
        "video_codec": facts.video_codec,
        "audio": facts.audio_codec or "none",
        "aspect": _aspect(video),
        "warnings": [t(key, lang) for key in video.verdict.warnings],
        "not_checked": [t(key, lang) for key in video.verdict.not_checked],
    }


def _facts(video: LocalVideo, settings: Settings, lang: Lang) -> dict[str, object]:
    return {
        **video_facts(video, lang),
        "bucket_label": settings.media_bucket_label,
        "key_pattern": f"{settings.media_key_prefix}/{RANDOM_NAME}{video.ext}",
        "public_url": f"{REDACTED}/{settings.media_key_prefix}/{RANDOM_NAME}{video.ext}",
    }


def _resumable_fields(video: LocalVideo, lang: Lang) -> dict[str, object]:
    """Route B preview: the video facts, the route and its UNVERIFIED note; no bucket fields exist."""
    base = _facts(video, Settings(), lang)
    for name in ("bucket_label", "key_pattern", "public_url"):
        base.pop(name)
    return {
        **base,
        "route": "resumable (experimental)",
        "route_note": t("publish.resumable_unverified", lang),
    }


def publish_file_specs(
    rt: ReadRuntime, guard: GuardPort, settings: Settings, deps: PublishDeps, ports: FilePorts
) -> list[ToolSpec]:
    service = PublishService(rt, guard, settings, deps)

    async def publish_reel_file(
        file_path: FilePath,
        is_ai_generated: AiFlag,
        caption: Caption = "",
        share_to_feed: Annotated[bool, Field(description="Also show the Reel in the main feed")] = True,
        cover_file_path: CoverFilePath | None = None,
        cover_url: CoverUrl = None,
        user_tags: UserTags = None,
        location_id: LocationId = None,
        collaborators: Collaborators = None,
        trial_graduation_strategy: TrialGraduation = None,
        is_paid_partnership: PaidPartnership = False,
        branded_content_sponsor_ids: SponsorIds = None,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> PublishResult:
        if cover_file_path is not None and cover_url is not None:
            raise ToolProblem("publish.cover_both")
        extras = build_extras(
            "reel",
            lang=rt.lang,
            graph_host=settings.graph_host,
            user_tags=user_tags,
            location_id=location_id,
            collaborators=collaborators,
            cover_url=cover_url,
            cover_from_file=cover_file_path is not None,
            trial_graduation=trial_graduation_strategy,
            paid_partnership=is_paid_partnership,
            sponsor_ids=branded_content_sponsor_ids,
        )
        intake = await intake_reel_file(rt, settings, ports, file_path)
        found, config, resumable = intake.video, intake.config, intake.resumable
        cover = None
        if cover_file_path is not None:
            if resumable:
                raise ToolProblem("publish.cover_needs_bucket")
            cover_intake = await intake_image_files(rt, settings, ports, [cover_file_path])
            cover_image = cover_intake.images[0]
            cover = CoverSource(cover_image.resolved_path, cover_image.sha256, cover_image.size)
        extra_params = extras.container_params()
        if resumable:
            params = resumable_reel_params(
                caption, ai=is_ai_generated, share_to_feed=share_to_feed, extras=extra_params
            )
            kind: JobKind = "reel_resumable"
            fields = _resumable_fields(found, rt.lang)
            uploader = make_resumable_uploader(
                uploader=rt.resumable_uploader(),
                path=found.resolved_path,
                sha256=found.sha256,
                size=found.size,
            )
        else:
            assert config is not None  # noqa: S101 - narrowed above
            params = reel_params(
                "", caption, ai=is_ai_generated, share_to_feed=share_to_feed, extras=extra_params
            )
            kind = "reel_file"
            fields = _facts(found, settings, rt.lang)
            uploader = make_file_uploader(
                ports=ports,
                config=config,
                settings=settings,
                path=found.resolved_path,
                sha256=found.sha256,
                size=found.size,
                ext=found.ext,
                is_mov=found.is_mov,
                params=params,
                cover=cover,
            )
        covered = {} if cover is None else {"cover_sha256": cover.sha256, "cover_size": cover.size}
        request = build_reel_file_request(
            with_extras(
                {
                    "file_sha256": found.sha256,
                    "file_size": found.size,
                    "file_ext": found.ext,
                    "caption": caption,
                    "is_ai_generated": is_ai_generated,
                    "share_to_feed": share_to_feed,
                    **covered,
                    **({"route": "resumable"} if resumable else {}),
                },
                extras,
            ),
            kind=kind,
            params=params,
            preview_fields=fields,
            uploader=uploader,
        )
        request = attach_extras(request, extras, rt.lang)
        return await service.run(
            request, dry_run=dry_run, confirm_token=confirm_token, idempotency_key=idempotency_key
        )

    return [
        publish_tool_spec(
            "publish_reel_file",
            "Publish a Reel from a file",
            FILE_DESCRIPTION,
            publish_reel_file,
        )
    ]
