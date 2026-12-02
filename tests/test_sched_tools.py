"""schedule_post: image and carousel queued through the guard as local writes, against fakes only."""

from dataclasses import replace
from typing import Any

import respx

from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.scheduling.model import ScheduleState
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, EXPERIMENTAL_TITLE, WRITE
from tests.fakes.schedule_tool_rig import GOOD_RUNNER, ScheduleToolRig, data, text_of

IMAGE = "https://media.example.test/a.jpg"
CAPTION = "A private caption for the test"
WHEN = "2026-11-21T09:00"  # 09:00 in America/Sao_Paulo, a Saturday
WHEN_UTC = "2026-11-21T12:00:00+00:00"


def _args(**extra: Any) -> dict[str, Any]:
    return {"publish_at": WHEN, "image_url": IMAGE, "caption": CAPTION, "is_ai_generated": True, **extra}


async def test_listed_only_with_publish_and_labelled(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    off = ScheduleToolRig(canary, write_capabilities=[])
    tools = {tool.name: tool for tool in await rig.tools()}
    assert {"schedule_post", "schedule_reel"} <= set(tools)
    assert not {"schedule_post", "schedule_reel"} & {tool.name for tool in await off.tools()}
    tool = tools["schedule_post"]
    assert EXPERIMENTAL_TITLE not in (tool.title or "") and EXPERIMENTAL not in (tool.description or "")
    reel = tools["schedule_reel"]  # not tried live yet: keeps its label
    assert EXPERIMENTAL_TITLE in (reel.title or "") and EXPERIMENTAL in (reel.description or "")
    assert WRITE in (tool.description or "")
    assert "on, awake and logged in" in (tool.description or "")
    assert {"publish_at", "is_ai_generated"} <= set(tool.input_schema["required"])
    assert "default" not in tool.input_schema["properties"]["is_ai_generated"]
    items = tool.input_schema["properties"]["items"]
    assert any(b.get("maxItems") == 20 and b.get("minItems") == 2 for b in items["anyOf"])


async def test_exactly_one_of_image_url_and_items(canary: str, fake_graph: respx.MockRouter) -> None:
    rig = ScheduleToolRig(canary)
    both = _args(items=[{"url": IMAGE}, {"url": IMAGE}])
    neither = {"publish_at": WHEN, "is_ai_generated": True}
    for args in (both, neither):
        result = await rig.call("schedule_post", args)
        assert result.is_error and t("sched.need_one_image_source", "en") in text_of(result)
    assert rig.rows() == [] and not fake_graph.calls


async def test_not_a_mac_and_not_installed_are_plain_refusals(canary: str) -> None:
    linux = ScheduleToolRig(canary, platform="linux")
    result = await linux.call("schedule_post", _args())
    assert result.is_error and t("sched.runner_not_available_here", "en") in text_of(result)
    bare = ScheduleToolRig(canary, runner=replace(GOOD_RUNNER, installed=False))
    result = await bare.call("schedule_post", _args())
    assert result.is_error and t("sched.runner_not_installed", "en") in text_of(result)
    assert linux.rows() == [] and bare.rows() == []


async def test_missing_token_is_the_usual_fix_message(canary: str) -> None:
    rig = ScheduleToolRig(canary, token=False)
    result = await rig.call("schedule_post", _args())
    assert result.is_error and t("fix.token_missing", "en") in text_of(result)
    assert rig.rows() == []


async def test_time_problems_are_plain_and_queue_nothing(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    cases = {
        "tomorrow morning": "sched.time_bad_format",
        "2026-11-20T12:01:00Z": "sched.time_too_soon",
        "2026-11-19T09:00": "sched.time_too_soon",
        "2027-06-01T09:00": "sched.time_too_far",
    }
    for text, key in cases.items():
        result = await rig.call("schedule_post", _args(publish_at=text))
        assert result.is_error and t(key, "en") in text_of(result), text
    assert rig.rows() == []


async def test_a_time_without_offset_needs_a_zone(canary: str) -> None:
    rig = ScheduleToolRig(canary, timezone=None)
    result = await rig.call("schedule_post", _args())
    assert result.is_error and t("sched.timezone_needed", "en") in text_of(result)
    fine = await rig.call("schedule_post", _args(publish_at="2026-11-21T09:00-03:00"))
    assert data(fine)["status"] == "queued"


async def test_private_address_is_refused_and_expiring_links_only_warn(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    private = await rig.call("schedule_post", _args(image_url="https://intranet.example.test/a.jpg"))
    assert private.is_error and t("publish.url_private_address", "en") in text_of(private)
    signed = f"{IMAGE}?X-Amz-Expires=300&X-Amz-Signature=abc"
    out = data(await rig.call("schedule_post", _args(image_url=signed)))
    assert out["status"] == "queued" and t("sched.url_may_expire", "en") in out["warnings"]


async def test_an_image_is_queued_with_local_time_and_no_caption_echo(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = ScheduleToolRig(canary)
    result = await rig.call("schedule_post", _args(alt_text="A picture"))
    out = data(result)
    assert out["status"] == "queued" and len(out["schedule_id"]) == 32
    assert out["when"] == "Saturday, November 21, 09:00 (America/Sao_Paulo)"
    assert out["zone"] == "America/Sao_Paulo" and out["when_utc"] == WHEN_UTC
    assert t("sched.queued", "en", when=out["when"]) == out["message"]
    assert "awake" in out["message"]
    assert CAPTION not in "".join(rig.seen)
    (row,) = rig.rows()
    assert row.schedule_id == out["schedule_id"] and row.state is ScheduleState.QUEUED
    assert row.replay_tool == "publish_image" and row.kind == "image"
    assert row.args == {
        "image_url": IMAGE,
        "caption": CAPTION,
        "is_ai_generated": True,
        "alt_text": "A picture",
    }
    assert row.payload_hash == canonical_hash("publish_image", row.args)
    assert row.scheduled_at == 1_795_262_400.0 and row.display_tz == "America/Sao_Paulo"
    assert row.ig_user_id == rig.settings.ig_user_id and row.spool_name is None
    assert row.after_untrusted_read is False
    assert not fake_graph.calls


async def test_a_carousel_is_queued(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    items = [{"url": IMAGE}, {"url": "https://media.example.test/b.jpg", "kind": "image"}]
    out = data(
        await rig.call("schedule_post", {"publish_at": WHEN, "items": items, "is_ai_generated": False})
    )
    assert out["status"] == "queued"
    (row,) = rig.rows()
    assert row.replay_tool == "publish_carousel" and row.kind == "carousel"
    assert row.args["items"][1]["url"] == "https://media.example.test/b.jpg"
    assert row.payload_hash == canonical_hash("publish_carousel", row.args)


async def test_a_bad_carousel_size_is_refused_by_the_schema(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    result = await rig.call(
        "schedule_post", {"publish_at": WHEN, "items": [{"url": IMAGE}], "is_ai_generated": True}
    )
    assert result.is_error and rig.rows() == []


async def test_dry_run_previews_and_inserts_nothing(canary: str, fake_graph: respx.MockRouter) -> None:
    rig = ScheduleToolRig(canary)
    out = data(await rig.call("schedule_post", _args(dry_run=True)))
    assert out["status"] == "dry_run" and out["when"] == "Saturday, November 21, 09:00 (America/Sao_Paulo)"
    fields = out["preview"]["fields"]
    assert fields["caption_chars"] == len(CAPTION) and fields["url_host"] == "media.example.test"
    assert fields["kind"] == "image" and fields["zone"] == "America/Sao_Paulo"
    assert t("sched.grace_note", "en", minutes=120) in fields["grace_note"]
    assert CAPTION not in "".join(rig.seen)
    assert rig.rows() == [] and not fake_graph.calls


async def test_the_never_late_policy_has_its_own_note(canary: str) -> None:
    rig = ScheduleToolRig(canary, schedule_late_policy="never_late")
    out = data(await rig.call("schedule_post", _args(dry_run=True)))
    assert out["preview"]["fields"]["grace_note"] == t("sched.grace_note_never", "en")


async def test_confirm_mode_issues_a_token_bound_to_the_content_and_the_time(canary: str) -> None:
    rig = ScheduleToolRig(canary, approval_mode="confirm")
    first = data(await rig.call("schedule_post", _args()))
    assert first["status"] == "approval_required" and first["pending_id"] and rig.rows() == []
    token = rig.token_for(first["pending_id"])
    later = await rig.call("schedule_post", _args(publish_at="2026-11-22T09:00", confirm_token=token))
    assert later.is_error and t("write.token_changed", "en") in text_of(later) and rig.rows() == []
    again = data(await rig.call("schedule_post", _args()))
    token = rig.token_for(again["pending_id"])
    done = data(await rig.call("schedule_post", _args(confirm_token=token)))
    assert done["status"] == "queued" and len(rig.rows()) == 1
    reused = await rig.call("schedule_post", _args(confirm_token=token))
    assert len(rig.rows()) == 1 and (reused.is_error or data(reused)["status"] == "duplicate")


async def test_auto_mode_treats_the_request_as_the_approval(canary: str) -> None:
    rig = ScheduleToolRig(canary, approval_mode="auto")
    assert data(await rig.call("schedule_post", _args()))["status"] == "queued"


async def test_the_same_request_twice_is_one_item(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    first = data(await rig.call("schedule_post", _args()))
    second = data(await rig.call("schedule_post", _args()))
    assert second["status"] == "duplicate" and second["schedule_id"] == first["schedule_id"]
    assert len(rig.rows()) == 1


async def test_an_explicit_idempotency_key_dedupes_across_the_store_window(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    first = data(await rig.call("schedule_post", _args(idempotency_key="my-first-request")))
    again = data(await rig.call("schedule_post", _args(idempotency_key="my-first-request")))
    assert again["status"] == "duplicate" and again["schedule_id"] == first["schedule_id"]
    (row,) = rig.rows()
    assert row.request_key == "my-first-request"


async def test_a_week_of_posts_never_trips_the_burst_cap(canary: str) -> None:
    rig = ScheduleToolRig(canary, write_burst_max=3, write_cap_per_hour=3, write_cap_per_day=3)
    for day in range(21, 28):
        out = data(await rig.call("schedule_post", _args(publish_at=f"2026-11-{day}T09:00")))
        assert out["status"] == "queued", out
    assert len(rig.rows()) == 7
    events = rig.audit_events()
    assert events and all(e["remote"] is False for e in events if e["tool"] == "schedule_post")
    assert not [e for e in events if e["tool"] == "schedule_post" and e["event"] == "rejected"]


async def test_the_audit_line_is_a_local_interactive_schedule_write(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    await rig.call("schedule_post", _args())
    started = [e for e in rig.audit_events() if e["event"] == "started"]
    assert len(started) == 1
    line = started[0]
    assert line["tool"] == "schedule_post" and line["capability"] == "publish"
    assert line["origin"] == "interactive" and line["remote"] is False
    assert line["payload"]["publish_at_utc"] == WHEN_UTC
    assert line["after_untrusted_read"] is False


async def test_the_taint_marker_is_stored_and_audited(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    rig.safety.taint.mark_untrusted_read(rig.wall.now())
    out = data(await rig.call("schedule_post", _args()))
    assert out["status"] == "queued"
    (row,) = rig.rows()
    assert row.after_untrusted_read is True
    started = [e for e in rig.audit_events() if e["event"] == "started"]
    assert started[0]["after_untrusted_read"] is True


async def test_a_warning_is_given_when_the_helper_is_switched_off(canary: str) -> None:
    rig = ScheduleToolRig(canary, runner=replace(GOOD_RUNNER, loaded=False))
    out = data(await rig.call("schedule_post", _args()))
    assert out["status"] == "queued" and t("sched.runner_not_loaded", "en") in out["warnings"]
