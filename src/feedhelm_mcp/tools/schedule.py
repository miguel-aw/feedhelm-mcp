"""schedule_post and schedule_reel: queue a publish for a later time [EXPERIMENTAL].

Thin shells: bounded inputs in, one ScheduleService call, a ScheduleResult out. The approval happens
here (auto mode: the person's request; confirm mode: a token bound to the content and the time), and
the small background helper later publishes exactly what was stored. Nothing is sent to Meta now.
"""

from typing import Annotated

from pydantic import Field

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.builder import reel_params, resumable_reel_params
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.publish.flow import JobKind
from feedhelm_mcp.publish.limits_table import CAROUSEL_MAX_ITEMS, CAROUSEL_MIN_ITEMS
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.tools.descriptions import describe
from feedhelm_mcp.tools.inputs import ConfirmToken, DryRun, IdemKey
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.publish import AiFlag, AltText, Caption, PublicUrl, publish_tool_spec
from feedhelm_mcp.tools.publish_file import FilePath, video_facts
from feedhelm_mcp.tools.publish_models import CarouselItem
from feedhelm_mcp.tools.publish_requests import (
    build_carousel_request,
    build_image_request,
    build_reel_file_request,
    build_reel_url_request,
)
from feedhelm_mcp.tools.reel_intake import intake_reel_file
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.schedule_models import ScheduleResult
from feedhelm_mcp.tools.schedule_run import QueuePlan, ScheduleDeps, ScheduleService, SpoolSource
from feedhelm_mcp.tools.spec import ToolSpec

PublishAt = Annotated[
    str,
    Field(
        min_length=1,
        max_length=40,
        description="When to publish, like 2026-11-21T09:00 (read in the person's time zone) or "
        "2026-11-21T09:00-03:00 (with the UTC offset)",
    ),
]

HELPER_EXPLAINED = (
    "A small helper on the person's Mac publishes it at that time, so the computer must be on, awake "
    "and logged in then. If it was off or asleep, the post still goes out when the computer wakes, but "
    "only within the late-post window set in the settings; after that it is skipped and reported, never "
    "posted by surprise. Nothing is sent to Instagram now. "
)
POST_DESCRIPTION = describe(
    "Schedules an image or a carousel (2 to 10 items) from public https links for a later time. "
    + HELPER_EXPLAINED
    + "The links must still work at that time. Always set is_ai_generated honestly. Use dry_run first "
    "to see the local time and the late-post rule. Use list_scheduled to see what is waiting.",
    write=True,
    untrusted=True,
)
REEL_DESCRIPTION = describe(
    "Schedules a Reel for a later time, from a public https video link or from a video file on the "
    "person's own computer. A file is copied into a private folder of this app when the post is "
    "approved, so the exact approved file is the one that gets posted. "
    + HELPER_EXPLAINED
    + "Always set is_ai_generated honestly. Use dry_run first.",
    experimental=True,
    write=True,
    untrusted=True,
)


def _need_one(first: object, second: object, key: str) -> None:
    if (first is None) == (second is None):
        raise ToolProblem(key)


def schedule_specs(
    rt: ReadRuntime,
    guard: GuardPort,
    settings: Settings,
    deps: PublishDeps,
    sdeps: ScheduleDeps,
    ports: FilePorts | None = None,
) -> list[ToolSpec]:
    service = ScheduleService(rt, guard, settings, deps, sdeps)

    async def schedule_post(
        publish_at: PublishAt,
        is_ai_generated: AiFlag,
        caption: Caption = "",
        image_url: PublicUrl | None = None,
        items: Annotated[
            list[CarouselItem],
            Field(min_length=CAROUSEL_MIN_ITEMS, max_length=CAROUSEL_MAX_ITEMS, description="In order"),
        ]
        | None = None,
        alt_text: AltText = None,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> ScheduleResult:
        _need_one(image_url, items, "sched.need_one_image_source")
        when = await service.prepare(publish_at)
        if items is not None:
            request = build_carousel_request(
                {
                    "items": [item.model_dump() for item in items],
                    "caption": caption,
                    "is_ai_generated": is_ai_generated,
                }
            )
            replay_tool = "publish_carousel"
        else:
            request = build_image_request(
                {
                    "image_url": image_url,
                    "caption": caption,
                    "is_ai_generated": is_ai_generated,
                    "alt_text": alt_text,
                }
            )
            replay_tool = "publish_image"
        plan = QueuePlan("schedule_post", replay_tool, request)  # type: ignore[arg-type]
        return await service.queue(
            plan, when, dry_run=dry_run, confirm_token=confirm_token, idempotency_key=idempotency_key
        )

    async def schedule_reel(
        publish_at: PublishAt,
        is_ai_generated: AiFlag,
        caption: Caption = "",
        video_url: PublicUrl | None = None,
        file_path: FilePath | None = None,
        share_to_feed: Annotated[bool, Field(description="Also show the Reel in the main feed")] = True,
        thumb_offset_ms: Annotated[
            int | None, Field(default=None, ge=0, description="Cover frame in milliseconds; video links only")
        ] = None,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> ScheduleResult:
        _need_one(video_url, file_path, "sched.need_one_video_source")
        if file_path is not None and thumb_offset_ms is not None:
            raise ToolProblem("sched.thumb_url_only")
        if file_path is not None and ports is None:
            raise ToolProblem("publish.bucket_not_configured")
        when = await service.prepare(publish_at)
        if file_path is not None and ports is not None:
            plan = await _file_plan(rt, settings, ports, file_path, caption, is_ai_generated, share_to_feed)
        else:
            request = build_reel_url_request(
                {
                    "video_url": video_url,
                    "caption": caption,
                    "is_ai_generated": is_ai_generated,
                    "share_to_feed": share_to_feed,
                    "thumb_offset_ms": thumb_offset_ms,
                }
            )
            plan = QueuePlan("schedule_reel", "publish_reel", request)
        return await service.queue(
            plan, when, dry_run=dry_run, confirm_token=confirm_token, idempotency_key=idempotency_key
        )

    return [
        publish_tool_spec("schedule_post", "Schedule a post", POST_DESCRIPTION, schedule_post),
        publish_tool_spec(
            "schedule_reel", "Schedule a Reel", REEL_DESCRIPTION, schedule_reel, experimental=True
        ),
    ]


async def _file_plan(
    rt: ReadRuntime,
    settings: Settings,
    ports: FilePorts,
    file_path: str,
    caption: str,
    ai: bool,
    share_to_feed: bool,
) -> QueuePlan:
    """The local-file Reel as stored: hash, size and extension only, plus the file to copy once approved."""
    intake = await intake_reel_file(rt, settings, ports, file_path)
    found = intake.video
    if intake.resumable:
        params = resumable_reel_params(caption, ai=ai, share_to_feed=share_to_feed)
        kind: JobKind = "reel_resumable"
    else:
        params = reel_params("", caption, ai=ai, share_to_feed=share_to_feed)
        kind = "reel_file"
    request = build_reel_file_request(
        {
            "file_sha256": found.sha256,
            "file_size": found.size,
            "file_ext": found.ext,
            "caption": caption,
            "is_ai_generated": ai,
            "share_to_feed": share_to_feed,
            **({"route": "resumable"} if intake.resumable else {}),
        },
        kind=kind,
        params=params,
        preview_fields=video_facts(found, rt.lang),
        uploader=None,
    )
    return QueuePlan(
        "schedule_reel",
        "publish_reel_file",
        request,
        SpoolSource(found.resolved_path, found.sha256, found.ext),
    )
