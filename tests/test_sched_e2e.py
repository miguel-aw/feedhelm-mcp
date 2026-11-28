"""End to end over the real MCP protocol: schedule, let the clock pass, run the helper, ask what happened."""

import respx

from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.runner.tick import run_tick
from tests.fakes.publish_graph import (
    account_route,
    create_route,
    publish_route,
    quota_route,
    readback_route,
    status_route,
)
from tests.fakes.schedule_tool_rig import ScheduleToolRig, data

CID = "17910000001"
MID = "17920000001"
CAPTION = "Hello from the end to end test"
IMAGE = "https://media.example.test/a.jpg"
WHEN = "2026-11-20T09:10"  # ten minutes after the fake clock, in America/Sao_Paulo


def _routes(router: respx.MockRouter) -> respx.Route:
    account_route(router)
    quota_route(router)
    create_route(router, [CID])
    status_route(router, CID, [("FINISHED", None)])
    publish = publish_route(router, MID)
    readback_route(router, MID, caption=CAPTION)
    return publish


async def _tick(rig: ScheduleToolRig) -> int:
    async with rig.rt.session():
        report = await run_tick(rig.tick_deps())
    return report.published


async def _minutes(rig: ScheduleToolRig, count: int) -> int:
    """The computer stays awake: the helper runs once a minute. Returns how many posts went out."""
    published = 0
    for _ in range(count):
        rig.wall.advance(60)
        published += await _tick(rig)
    return published


async def test_schedule_then_tick_then_ask_publishes_exactly_once(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _routes(fake_graph)
    rig = ScheduleToolRig(canary)
    queued = data(
        await rig.call(
            "schedule_post",
            {"publish_at": WHEN, "image_url": IMAGE, "caption": CAPTION, "is_ai_generated": True},
        )
    )
    assert queued["status"] == "queued" and not fake_graph.calls  # nothing reaches Instagram yet
    waiting = data(await rig.call("list_scheduled", {}))
    assert [e["schedule_id"] for e in waiting["upcoming"]] == [queued["schedule_id"]]
    assert await _minutes(rig, 9) == 0  # not due yet: the helper does nothing
    assert publish.call_count == 0
    assert await _minutes(rig, 1) == 1
    assert await _minutes(rig, 3) == 0  # later passes never post it again
    assert publish.call_count == 1
    after = data(await rig.call("list_scheduled", {"include_done": True}))
    assert after["upcoming"] == []
    (done,) = after["done"]
    assert done["schedule_id"] == queued["schedule_id"] and done["media_id"] == MID
    assert after["since_you_last_asked"] == [f"{queued['when']}: {t('sched.item.published', 'en')}"]
    again = data(await rig.call("list_scheduled", {"include_done": True}))
    assert again["since_you_last_asked"] == []
    events = rig.audit_events()
    local = [e for e in events if e["tool"] == "schedule_post" and e["event"] == "started"]
    assert len(local) == 1 and local[0]["remote"] is False and local[0]["origin"] == "interactive"
    mine = [e for e in events if e["tool"] == "publish_image"]
    assert {(e["event"], e["origin"], e["remote"]) for e in mine} >= {
        ("started", "scheduled", True),
        ("done", "scheduled", True),
    }


async def test_confirm_mode_asks_once_when_scheduling_and_never_when_the_helper_runs(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _routes(fake_graph)
    rig = ScheduleToolRig(canary, approval_mode="confirm")
    args = {"publish_at": WHEN, "image_url": IMAGE, "caption": CAPTION, "is_ai_generated": True}
    first = data(await rig.call("schedule_post", args))
    assert first["status"] == "approval_required" and rig.rows() == []
    token = rig.token_for(first["pending_id"])
    queued = data(await rig.call("schedule_post", {**args, "confirm_token": token}))
    assert queued["status"] == "queued"
    assert await _minutes(rig, 10) == 1  # the helper needs no token: the person approved when scheduling
    assert publish.call_count == 1
    done = data(await rig.call("list_scheduled", {"include_done": True}))["done"]
    assert [e["media_id"] for e in done] == [MID]


async def test_a_cancelled_post_is_never_published(canary: str, fake_graph: respx.MockRouter) -> None:
    publish = _routes(fake_graph)
    rig = ScheduleToolRig(canary)
    queued = data(
        await rig.call(
            "schedule_post",
            {"publish_at": WHEN, "image_url": IMAGE, "caption": CAPTION, "is_ai_generated": True},
        )
    )
    cancelled = data(await rig.call("cancel_scheduled", {"schedule_id": queued["schedule_id"]}))
    assert cancelled["status"] == "cancelled"
    assert await _minutes(rig, 12) == 0 and publish.call_count == 0


async def test_a_computer_that_slept_publishes_late_and_says_so_in_plain_words(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _routes(fake_graph)
    rig = ScheduleToolRig(canary)
    await rig.call(
        "schedule_post", {"publish_at": WHEN, "image_url": IMAGE, "caption": CAPTION, "is_ai_generated": True}
    )
    assert await _minutes(rig, 1) == 0
    rig.wall.advance(40 * 60)  # the lid was closed past the planned time, but inside the grace window
    assert await _tick(rig) == 1 and publish.call_count == 1
    told = data(await rig.call("list_scheduled", {}))["since_you_last_asked"]
    assert any("asleep or off" in line for line in told)
    assert any(t("sched.published_late", "en", minutes=31) in line for line in told)
    assert data(await rig.call("list_scheduled", {}))["since_you_last_asked"] == []


async def test_a_computer_that_slept_past_the_grace_window_posts_nothing(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _routes(fake_graph)
    rig = ScheduleToolRig(canary, schedule_grace_minutes=30)
    queued = data(
        await rig.call(
            "schedule_post",
            {"publish_at": WHEN, "image_url": IMAGE, "caption": CAPTION, "is_ai_generated": True},
        )
    )
    rig.wall.advance(3 * 3600)
    assert await _tick(rig) == 0 and publish.call_count == 0 and not fake_graph.calls
    out = data(await rig.call("list_scheduled", {}))
    assert [e["schedule_id"] for e in out["missed"]] == [queued["schedule_id"]]
    assert any(t("sched.missed", "en") in line for line in out["since_you_last_asked"])
