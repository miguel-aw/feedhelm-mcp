"""list_scheduled: "what is scheduled?" in plain language [EXPERIMENTAL].

Local only. It shows the length of each caption and the host of each link, never the text, because the
queue is the person's own data but the model may read the answer. Finished posts that the person has
not heard about yet are told once, then marked as reported.
"""

import asyncio
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import Field

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import MESSAGES, Lang, t
from feedhelm_mcp.i18n.when import format_when
from feedhelm_mcp.scheduling.model import RunnerKey, ScheduledItem, ScheduleState
from feedhelm_mcp.scheduling.status import runner_health
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.schedule_models import ScheduledView, ScheduleListResult
from feedhelm_mcp.tools.schedule_run import ScheduleDeps
from feedhelm_mcp.tools.spec import ToolSpec

SECONDS_PER_DAY = 86_400
FAILED_STATES = {
    ScheduleState.FAILED: "failed",
    ScheduleState.MISSED: "missed",
    ScheduleState.UNKNOWN: "needs_check",
}

LIST_DESCRIPTION = describe(
    "Answers 'what is scheduled?': posts waiting for their time, posts that failed or were missed, "
    "and posts that need the person to look at Instagram, in the person's local time, plus how the "
    "scheduled-post helper is doing. Set include_done to also list posts already published or "
    "cancelled. It also tells, once, what went out late or was missed since the last time it was "
    "asked. It never shows caption text, only its length.",
)


def _zone(settings: Settings) -> ZoneInfo:
    return ZoneInfo(settings.timezone or "UTC")


def _moment(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def _source(item: ScheduledItem, lang: Lang) -> str:
    args = item.args
    if item.replay_tool == "publish_reel_file":
        return t("sched.list.local_file", lang)
    first = args.get("image_url") or args.get("video_url")
    if first is None and args.get("items"):
        first = args["items"][0].get("url")
    return (urlsplit(str(first)).hostname or "") if first else ""


def item_message(item: ScheduledItem, lang: Lang) -> str:
    """One plain sentence for the item's current state."""
    state = item.state
    if state is ScheduleState.QUEUED:
        return t("sched.item.waiting", lang)
    if state is ScheduleState.RUNNING:
        return t("sched.item.running", lang)
    if state is ScheduleState.PUBLISHED:
        if item.late_seconds:
            return t("sched.published_late", lang, minutes=item.late_seconds // 60)
        return t("sched.item.published", lang)
    if state is ScheduleState.CANCELLED:
        return t("sched.item.cancelled", lang)
    if item.error_key is not None and item.error_key in MESSAGES:
        return t(item.error_key, lang)
    fallback = {
        ScheduleState.MISSED: "sched.missed",
        ScheduleState.UNKNOWN: "sched.check_instagram",
    }.get(state, "sched.item.failed")
    return t(fallback, lang)


def _view(item: ScheduledItem, zone: ZoneInfo, lang: Lang) -> ScheduledView:
    moment = _moment(item.scheduled_at)
    caption = item.args.get("caption")
    return ScheduledView(
        schedule_id=item.schedule_id,
        kind=item.kind,
        when_local=format_when(moment, ZoneInfo(item.display_tz) if item.display_tz else zone, lang),
        when_utc=moment.isoformat(),
        state=item.state.value,
        caption_chars=len(caption) if isinstance(caption, str) else None,
        source=_source(item, lang),
        late_minutes=None if not item.late_seconds else item.late_seconds // 60,
        media_id=item.media_id,
        message=item_message(item, lang),
    )


async def runner_line(sdeps: ScheduleDeps, settings: Settings, lang: Lang) -> str:
    """How the helper is doing, as one or two plain sentences."""
    status = await asyncio.to_thread(sdeps.runner_status)
    now = sdeps.clock.now()
    line = t(runner_health(status, now.timestamp(), settings.runner_gap_seconds), lang)
    if status.last_tick_at is None:
        return line
    when = format_when(_moment(status.last_tick_at), _zone(settings), lang)
    return f"{line} {t('sched.status.last_check', lang, when=when)}"


def _visible(item: ScheduledItem, now: float, keep_days: int, include_done: bool) -> bool:
    if item.state in (ScheduleState.QUEUED, ScheduleState.RUNNING):
        return True
    if item.state in (ScheduleState.PUBLISHED, ScheduleState.CANCELLED):
        return include_done
    recent = item.finished_at is not None and item.finished_at >= now - keep_days * SECONDS_PER_DAY
    return recent or item.reported_at is None


def _notices(sdeps: ScheduleDeps, settings: Settings, lang: Lang) -> list[str]:
    """Told once: an offline stretch and every finished post the person has not heard about."""
    store, zone = sdeps.store(), _zone(settings)
    lines: list[str] = []
    start, end = store.runner_get(RunnerKey.OFFLINE_GAP_FROM), store.runner_get(RunnerKey.OFFLINE_GAP_TO)
    if start is not None and end is not None:
        lines.append(
            t(
                "sched.list.offline_gap",
                lang,
                start=format_when(_moment(float(start)), zone, lang),
                end=format_when(_moment(float(end)), zone, lang),
            )
        )
    store.runner_delete(RunnerKey.OFFLINE_GAP_FROM)
    store.runner_delete(RunnerKey.OFFLINE_GAP_TO)
    fresh = store.unreported()
    for item in fresh:
        if item.state is not ScheduleState.CANCELLED:
            when = format_when(_moment(item.scheduled_at), ZoneInfo(item.display_tz), lang)
            lines.append(f"{when}: {item_message(item, lang)}")
    store.mark_reported([item.schedule_id for item in fresh])
    return lines


def schedule_list_specs(rt: ReadRuntime, settings: Settings, sdeps: ScheduleDeps) -> list[ToolSpec]:
    async def list_scheduled(
        include_done: Annotated[
            bool, Field(description="Also list posts already published or cancelled")
        ] = False,
    ) -> ScheduleListResult:
        lang, zone = rt.lang, _zone(settings)
        store = sdeps.store()
        now = sdeps.clock.now().timestamp()
        items = [
            item
            for item in store.list_items(include_done=True)
            if _visible(item, now, settings.schedule_missed_keep_days, include_done)
        ]
        groups: dict[str, list[ScheduledView]] = {
            "upcoming": [], "done": [], "failed": [], "missed": [], "needs_check": []
        }  # fmt: skip
        for item in items:
            if item.state in (ScheduleState.QUEUED, ScheduleState.RUNNING):
                name = "upcoming"
            else:
                name = FAILED_STATES.get(item.state, "done")
            groups[name].append(_view(item, zone, lang))
        groups["upcoming"].sort(key=lambda view: view.when_utc)
        counts = {name: len(views) for name, views in groups.items()}
        summary = (
            t(
                "sched.status.counts",
                lang,
                upcoming=counts["upcoming"],
                missed=counts["missed"],
                failed=counts["failed"],
            )
            if any(counts.values())
            else t("sched.list.empty", lang)
        )
        return ScheduleListResult(
            summary=summary,
            runner=await runner_line(sdeps, settings, lang),
            since_you_last_asked=_notices(sdeps, settings, lang),
            **groups,
        )

    return [
        ToolSpec(
            name="list_scheduled",
            title=title("What is scheduled"),
            description=LIST_DESCRIPTION,
            fn=list_scheduled,
            read_only=True,
            destructive=False,
            idempotent=False,
            open_world=False,
            requires_capability="publish",
        )
    ]
