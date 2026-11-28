"""list_scheduled: "what is scheduled?" in plain language, no caption text, notices shown once."""

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.scheduling.model import NewSchedule, RunnerKey, ScheduledItem, ScheduleState
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL_TITLE, READ_ONLY
from tests.fakes.schedule_tool_rig import GOOD_RUNNER, ScheduleToolRig, data, text_of

CAPTION = "SECRET-CAPTION-CANARY words that must never be listed"
URL = "https://media.example.test/a.jpg"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC).timestamp()


def _add(
    rig: ScheduleToolRig, n: int, *, due_in: float = 3600.0, tool: str = "publish_image", args: Any = None
) -> ScheduledItem:
    business = args or {"image_url": URL, "caption": CAPTION, "is_ai_generated": True, "alt_text": None}
    result = rig.store.insert(
        NewSchedule(
            replay_tool=tool,  # type: ignore[arg-type]
            kind="image",
            args=business,
            payload_hash=canonical_hash(tool, business),
            request_key=f"key-{n:04d}-abcdef",
            scheduled_at=NOW + due_in,
            display_tz="America/Sao_Paulo",
            ig_user_id=rig.settings.ig_user_id or "1",
        )
    )
    return result.item


def _publish(rig: ScheduleToolRig, item: ScheduledItem, *, late: int | None = None) -> None:
    store = rig.store
    assert store.claim(item.schedule_id, "a" * 32)
    assert store.finish(item.schedule_id, ScheduleState.PUBLISHED, media_id="1790001", late_seconds=late)


def _fail(rig: ScheduleToolRig, item: ScheduledItem, key: str = "fix.account_locked") -> None:
    assert rig.store.claim(item.schedule_id, "b" * 32)
    assert rig.store.finish(item.schedule_id, ScheduleState.FAILED, error_key=key)


async def test_listed_only_with_publish_read_only_and_labelled(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    off = ScheduleToolRig(canary, write_capabilities=[])
    tools = {tool.name: tool for tool in await rig.tools()}
    assert "list_scheduled" in tools and "list_scheduled" not in {tool.name for tool in await off.tools()}
    tool = tools["list_scheduled"]
    assert (tool.description or "").startswith(READ_ONLY)  # verified live 2026-11-24
    assert EXPERIMENTAL_TITLE not in (tool.title or "")
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is True and tool.annotations.open_world_hint is False


async def test_nothing_scheduled_says_so_and_still_shows_the_helper(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    out = data(await rig.call("list_scheduled", {}))
    assert out["summary"] == t("sched.list.empty", "en")
    assert out["upcoming"] == [] and out["done"] == [] and out["since_you_last_asked"] == []
    assert t("sched.runner_stale", "en") in out["runner"] or t("sched.runner_ok", "en") in out["runner"]


async def test_groups_and_plain_entries_without_caption_text(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    upcoming = _add(rig, 1)
    done = _add(rig, 2, due_in=-600)
    failed = _add(rig, 3, due_in=-500)
    missed = _add(rig, 4, due_in=-400)
    unsure = _add(rig, 5, due_in=-300)
    _publish(rig, done, late=600)
    _fail(rig, failed)
    assert rig.store.mark_missed(missed.schedule_id, "sched.missed")
    assert rig.store.claim(unsure.schedule_id, "c" * 32)
    assert rig.store.finish(unsure.schedule_id, ScheduleState.UNKNOWN, error_key="sched.check_instagram")
    result = await rig.call("list_scheduled", {"include_done": True})
    out = data(result)
    assert [e["schedule_id"] for e in out["upcoming"]] == [upcoming.schedule_id]
    assert [e["schedule_id"] for e in out["done"]] == [done.schedule_id]
    assert [e["schedule_id"] for e in out["failed"]] == [failed.schedule_id]
    assert [e["schedule_id"] for e in out["missed"]] == [missed.schedule_id]
    assert [e["schedule_id"] for e in out["needs_check"]] == [unsure.schedule_id]
    first = out["upcoming"][0]
    assert first["when_local"] == "Friday, November 20, 10:00 (America/Sao_Paulo)"
    assert first["when_utc"].startswith("2026-11-20T13:00:00")
    assert first["state"] == "queued" and first["caption_chars"] == len(CAPTION)
    assert first["source"] == "media.example.test" and first["late_minutes"] is None
    assert out["done"][0]["late_minutes"] == 10 and out["done"][0]["media_id"] == "1790001"
    assert out["failed"][0]["message"] == t("fix.account_locked", "en")
    assert out["needs_check"][0]["message"] == t("sched.check_instagram", "en")
    assert out["missed"][0]["message"] == t("sched.missed", "en")
    assert CAPTION not in "".join(rig.seen) and "SECRET-CAPTION" not in text_of(result)


async def test_published_and_cancelled_are_shown_only_when_asked(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    done = _add(rig, 1, due_in=-600)
    gone = _add(rig, 2)
    _publish(rig, done)
    assert rig.store.cancel(gone.schedule_id, "sched.cancelled_by_person")
    plain = data(await rig.call("list_scheduled", {}))
    assert plain["done"] == [] and plain["upcoming"] == []
    full = data(await rig.call("list_scheduled", {"include_done": True}))
    assert {e["schedule_id"] for e in full["done"]} == {done.schedule_id, gone.schedule_id}


async def test_a_local_video_has_no_host(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    args = {
        "file_sha256": "a" * 64,
        "file_size": 5,
        "file_ext": ".mp4",
        "caption": CAPTION,
        "is_ai_generated": True,
        "share_to_feed": True,
    }
    _add(rig, 1, tool="publish_reel_file", args=args)
    out = data(await rig.call("list_scheduled", {}))
    assert out["upcoming"][0]["source"] == t("sched.list.local_file", "en")


async def test_notices_are_shown_once_then_marked_reported(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    late = _add(rig, 1, due_in=-3000)
    missed = _add(rig, 2, due_in=-2000)
    _publish(rig, late, late=900)
    assert rig.store.mark_missed(missed.schedule_id, "sched.missed")
    first = data(await rig.call("list_scheduled", {}))
    notices = "\n".join(first["since_you_last_asked"])
    assert t("sched.published_late", "en", minutes=15) in notices
    assert t("sched.missed", "en") in notices
    assert len(first["since_you_last_asked"]) == 2
    again = data(await rig.call("list_scheduled", {}))
    assert again["since_you_last_asked"] == []
    assert rig.store.unreported() == []


async def test_a_cancelled_item_is_not_a_notice(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    gone = _add(rig, 1)
    assert rig.store.cancel(gone.schedule_id, "sched.cancelled_by_person")
    out = data(await rig.call("list_scheduled", {}))
    assert out["since_you_last_asked"] == [] and rig.store.unreported() == []


async def test_an_offline_gap_is_told_once(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    rig.store.runner_set(RunnerKey.OFFLINE_GAP_FROM, str(NOW - 7200))
    rig.store.runner_set(RunnerKey.OFFLINE_GAP_TO, str(NOW - 600))
    first = data(await rig.call("list_scheduled", {}))
    assert any("07:00" in line and "08:50" in line for line in first["since_you_last_asked"])
    again = data(await rig.call("list_scheduled", {}))
    assert again["since_you_last_asked"] == []
    assert rig.store.runner_get(RunnerKey.OFFLINE_GAP_FROM) is None


async def test_portuguese_names(canary: str) -> None:
    rig = ScheduleToolRig(canary, lang="pt-BR")
    _add(rig, 1)
    out = data(await rig.call("list_scheduled", {}))
    assert out["upcoming"][0]["when_local"] == "sexta-feira, 20 de novembro, 10:00 (America/Sao_Paulo)"


async def test_it_works_where_there_is_no_helper(canary: str) -> None:
    rig = ScheduleToolRig(canary, platform="linux")
    _add(rig, 1)
    out = data(await rig.call("list_scheduled", {}))
    assert out["runner"].startswith(t("sched.runner_not_available_here", "en"))
    assert len(out["upcoming"]) == 1


async def test_the_runner_line_names_the_last_check(canary: str) -> None:
    rig = ScheduleToolRig(canary, runner=replace(GOOD_RUNNER, last_tick_at=NOW - 30))
    out = data(await rig.call("list_scheduled", {}))
    assert t("sched.runner_ok", "en") in out["runner"]
    assert "Friday, November 20, 08:59" in out["runner"]


async def test_listing_does_not_mark_the_taint_clock(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    _add(rig, 1)
    await rig.call("list_scheduled", {})
    assert rig.safety.taint.recent(rig.wall.now(), 3600) is False
