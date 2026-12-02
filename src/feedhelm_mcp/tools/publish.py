"""The publish tools: publish_image, publish_carousel, continue_publish (and Reels later).

Each tool is a thin shell: bounded inputs in, one PublishService call, a PublishResult out. The AI
flag is a required parameter with no default; the person's own words decide it.
"""

from typing import Annotated

from pydantic import Field

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.publish.extras import with_extras
from feedhelm_mcp.publish.limits_table import CAPTION_LIMITS, CAROUSEL_MAX_ITEMS, CAROUSEL_MIN_ITEMS
from feedhelm_mcp.publish.urls import MAX_URL_CHARS
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.inputs import ConfirmToken, DryRun, IdemKey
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
from feedhelm_mcp.tools.publish_models import CarouselItem, PublishResult
from feedhelm_mcp.tools.publish_requests import (
    build_carousel_request,
    build_image_request,
    build_reel_url_request,
)
from feedhelm_mcp.tools.publish_run import PublishService
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.shapes import JOB_ID, SHORT_SCHEMA_MAX
from feedhelm_mcp.tools.spec import ToolSpec

PERMISSION = "instagram_content_publish"
ALT_MAX = 1000

AiFlag = Annotated[
    bool,
    Field(
        description="True when the picture or video was made or changed with AI. Set it from the person's "
        "own words; Instagram then shows its AI label."
    ),
]
Caption = Annotated[str, Field(max_length=CAPTION_LIMITS.max_chars, description="Caption text; may be empty")]
PublicUrl = Annotated[
    str, Field(min_length=1, max_length=MAX_URL_CHARS, description="Public https link anyone can open")
]
AltText = Annotated[
    str | None, Field(max_length=ALT_MAX, description="Optional description for screen readers")
]

IMAGE_DESCRIPTION = describe(
    "Publishes one image from a public https link as a new post. Always set is_ai_generated honestly. "
    "Use dry_run first to see the quota. It checks the AI label and the caption after publishing and "
    "reports both. If the answer is 'processing', do not call this again: use continue_publish with "
    "the job id. If the answer is 'unknown', do not publish again before the person checks Instagram.",
    write=True,
    untrusted=True,
)
CAROUSEL_DESCRIPTION = describe(
    "Publishes a carousel of 2 to 10 pictures or videos from public https links as one new post. The AI "
    "flag goes on the carousel as a whole. Use dry_run first. Videos can take minutes: if the answer is "
    "'processing', do not call this again; use continue_publish with the job id. If the answer is "
    "'unknown', do not publish again before the person checks Instagram.",
    write=True,
    untrusted=True,
)
REEL_DESCRIPTION = describe(
    "Publishes a Reel (a short vertical video) from a public https video link. Always set "
    "is_ai_generated honestly. Reels often take minutes to process: if the answer is 'processing', do "
    "not call this again; use continue_publish with the job id. If the answer is 'unknown', do not "
    "publish again before the person checks Instagram. Use dry_run first to see the quota.",
    experimental=True,
    write=True,
    untrusted=True,
)
CONTINUE_DESCRIPTION = describe(
    "Finishes or checks a publishing job that was still processing or whose result was unclear. Without "
    "a job id it lists the recent jobs. It never creates a new post and never publishes twice.",
    write=True,
    untrusted=True,
)


def publish_specs(rt: ReadRuntime, guard: GuardPort, settings: Settings, deps: PublishDeps) -> list[ToolSpec]:
    service = PublishService(rt, guard, settings, deps)

    async def publish_image(
        image_url: PublicUrl,
        is_ai_generated: AiFlag,
        caption: Caption = "",
        alt_text: AltText = None,
        user_tags: UserTags = None,
        location_id: LocationId = None,
        collaborators: Collaborators = None,
        is_paid_partnership: PaidPartnership = False,
        branded_content_sponsor_ids: SponsorIds = None,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> PublishResult:
        extras = build_extras(
            "image",
            lang=rt.lang,
            graph_host=settings.graph_host,
            user_tags=user_tags,
            location_id=location_id,
            collaborators=collaborators,
            paid_partnership=is_paid_partnership,
            sponsor_ids=branded_content_sponsor_ids,
        )
        args = {
            "image_url": image_url,
            "caption": caption,
            "is_ai_generated": is_ai_generated,
            "alt_text": alt_text,
        }
        request = attach_extras(build_image_request(with_extras(args, extras)), extras, rt.lang)
        return await service.run(
            request, dry_run=dry_run, confirm_token=confirm_token, idempotency_key=idempotency_key
        )

    async def publish_carousel(
        items: Annotated[
            list[CarouselItem],
            Field(min_length=CAROUSEL_MIN_ITEMS, max_length=CAROUSEL_MAX_ITEMS, description="In order"),
        ],
        is_ai_generated: AiFlag,
        caption: Caption = "",
        location_id: LocationId = None,
        collaborators: Collaborators = None,
        is_paid_partnership: PaidPartnership = False,
        branded_content_sponsor_ids: SponsorIds = None,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> PublishResult:
        extras = build_extras(
            "carousel",
            lang=rt.lang,
            graph_host=settings.graph_host,
            location_id=location_id,
            collaborators=collaborators,
            paid_partnership=is_paid_partnership,
            sponsor_ids=branded_content_sponsor_ids,
        )
        shown = [item.model_dump() for item in items]
        args = {"items": shown, "caption": caption, "is_ai_generated": is_ai_generated}
        request = attach_extras(build_carousel_request(with_extras(args, extras)), extras, rt.lang)
        return await service.run(
            request, dry_run=dry_run, confirm_token=confirm_token, idempotency_key=idempotency_key
        )

    async def publish_reel(
        video_url: PublicUrl,
        is_ai_generated: AiFlag,
        caption: Caption = "",
        share_to_feed: Annotated[bool, Field(description="Also show the Reel in the main feed")] = True,
        thumb_offset_ms: Annotated[
            int | None, Field(default=None, ge=0, description="Cover frame, in milliseconds")
        ] = None,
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
        extras = build_extras(
            "reel",
            lang=rt.lang,
            graph_host=settings.graph_host,
            user_tags=user_tags,
            location_id=location_id,
            collaborators=collaborators,
            cover_url=cover_url,
            trial_graduation=trial_graduation_strategy,
            paid_partnership=is_paid_partnership,
            sponsor_ids=branded_content_sponsor_ids,
        )
        args = {
            "video_url": video_url,
            "caption": caption,
            "is_ai_generated": is_ai_generated,
            "share_to_feed": share_to_feed,
            "thumb_offset_ms": thumb_offset_ms,
        }
        request = attach_extras(build_reel_url_request(with_extras(args, extras)), extras, rt.lang)
        return await service.run(
            request, dry_run=dry_run, confirm_token=confirm_token, idempotency_key=idempotency_key
        )

    async def continue_publish(
        job_id: Annotated[
            str | None,
            Field(default=None, max_length=SHORT_SCHEMA_MAX, description="Job id from an earlier publish"),
            JOB_ID,
        ] = None,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> PublishResult:
        if job_id is None:
            return await service.list_recent()
        return await service.resume(
            job_id, dry_run=dry_run, confirm_token=confirm_token, idempotency_key=idempotency_key
        )

    return [
        publish_tool_spec("publish_image", "Publish an image", IMAGE_DESCRIPTION, publish_image),
        publish_tool_spec("publish_carousel", "Publish a carousel", CAROUSEL_DESCRIPTION, publish_carousel),
        publish_tool_spec(
            "publish_reel", "Publish a Reel", REEL_DESCRIPTION, publish_reel, experimental=True
        ),
        publish_tool_spec(
            "continue_publish", "Finish or check a publishing job", CONTINUE_DESCRIPTION, continue_publish
        ),
    ]


def publish_tool_spec(
    name: str, label: str, description: str, fn: object, *, experimental: bool = False
) -> ToolSpec:
    return ToolSpec(
        name=name,
        title=title(label, experimental=experimental),
        description=description,
        fn=fn,  # type: ignore[arg-type]
        read_only=False,
        destructive=True,
        idempotent=False,
        experimental=experimental,
        untrusted_output=True,
        capability="publish",
        permission=PERMISSION,
    )
