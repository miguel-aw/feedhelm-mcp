"""cancel_scheduled and reschedule_scheduled: a queued post can be cancelled or moved, never once it runs."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.scheduling.model import NewSchedule, ScheduledItem, ScheduleState
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, EXPERIMENTAL_TITLE, WRITE
from tests.fakes.mp4_builder import Spec, build_mp4
from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import HeadRecorder, make_ports
from tests.fakes.schedule_tool_rig import ScheduleToolRig, data, text_of

URL = "https://media.example.test/a.jpg"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC).timestamp()
NEW_WHEN = "2026-11-22T10:30"  # 10:30 in America/Sao_Paulo
NEW_UTC = "2026-11-22T13:30:00+00:00"


def _add(
    rig: ScheduleToolRig, n: int = 1, *, due_in: float = 3600.0, tool: str = "publish_image"
) -> ScheduledItem:
    args: dict[str, Any] = {"image_url": URL, "caption": "caption", "is_ai_generated": True, "alt_text": None}
    if tool == "publish_reel_file":
        args = {
            "file_sha256": "a" * 64, "file_size": 5, "file_ext": ".mp4",
            "caption": "caption", "is_ai_generated": True, "share_to_feed": True,
        }  # fmt: skip
    return rig.store.insert(
        NewSchedule(
            replay_tool=tool,  # type: ignore[arg-type]
            kind="image",
            args=args,
            payload_hash=canonical_hash(tool, args),
            request_key=f"key-{n:04d}-abcdef",
            scheduled_at=NOW + due_in,
            display_tz="America/Sao_Paulo",
            ig_user_id=rig.settings.ig_user_id or "1",
        )
    ).item


def _row(rig: ScheduleToolRig, item: ScheduledItem) -> ScheduledItem:
    found = rig.store.get(item.schedule_id)
    assert found is not None
    return found


def _spool_names() -> list[str]:
    folder = state_dir() / "runner" / "spool"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def _local_events(rig: ScheduleToolRig, tool: str) -> list[dict[str, Any]]:
    return [e for e in rig.audit_events() if e["tool"] == tool]


# --- cancel ---


async def test_both_tools_are_listed_only_with_publish_and_verified_unlabelled(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    off = ScheduleToolRig(canary, write_capabilities=[])
    tools = {tool.name: tool for tool in await rig.tools()}
    gone = {tool.name for tool in await off.tools()}
    for name in ("cancel_scheduled", "reschedule_scheduled"):
        assert name in tools and name not in gone
        # verified live 2026-11-25: no label
        assert EXPERIMENTAL_TITLE not in (tools[name].title or "")
        assert EXPERIMENTAL not in (tools[name].description or "")
        assert WRITE in (tools[name].description or "")
        assert tools[name].input_schema["properties"]["schedule_id"]["pattern"] == "^[0-9a-f]{32}$"


async def test_cancel_a_queued_item(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    item = _add(rig)
    out = data(await rig.call("cancel_scheduled", {"schedule_id": item.schedule_id}))
    assert out["status"] == "cancelled" and out["schedule_id"] == item.schedule_id
    assert out["message"] == t("sched.cancelled", "en", when="Friday, November 20, 10:00 (America/Sao_Paulo)")
    row = _row(rig, item)
    assert row.state is ScheduleState.CANCELLED and row.error_key == "sched.cancelled_by_person"
    started = [e for e in _local_events(rig, "cancel_scheduled") if e["event"] == "started"]
    assert len(started) == 1 and started[0]["remote"] is False and started[0]["capability"] == "publish"


async def test_cancel_needs_no_token_even_in_confirm_mode(canary: str) -> None:
    rig = ScheduleToolRig(canary, approval_mode="confirm")
    item = _add(rig)
    out = data(await rig.call("cancel_scheduled", {"schedule_id": item.schedule_id}))
    assert out["status"] == "cancelled" and _row(rig, item).state is ScheduleState.CANCELLED


async def test_cancel_deletes_the_spool_file(canary: str, tmp_path: Path) -> None:
    ports = make_ports(FakeObjectStore(), Path.home(), HeadRecorder())
    rig = ScheduleToolRig(canary, ports)
    video = Path.home() / "clip.mp4"
    video.write_bytes(build_mp4(Spec()))
    queued = data(
        await rig.call(
            "schedule_reel",
            {
                "publish_at": "2026-11-21T09:00",
                "file_path": str(video),
                "caption": "c",
                "is_ai_generated": True,
            },
        )
    )
    assert len(_spool_names()) == 1
    out = data(await rig.call("cancel_scheduled", {"schedule_id": queued["schedule_id"]}))
    assert out["status"] == "cancelled" and _spool_names() == []


async def test_cancel_dry_run_changes_nothing(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    item = _add(rig)
    out = data(await rig.call("cancel_scheduled", {"schedule_id": item.schedule_id, "dry_run": True}))
    assert out["status"] == "dry_run" and _row(rig, item).state is ScheduleState.QUEUED


async def test_cancel_a_running_item_says_so_and_changes_nothing(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    item = _add(rig)
    assert rig.store.claim(item.schedule_id, "a" * 32)
    out = data(await rig.call("cancel_scheduled", {"schedule_id": item.schedule_id}))
    assert out["status"] == "unchanged" and out["message"] == t("sched.cancel_running", "en")
    assert _row(rig, item).state is ScheduleState.RUNNING


async def test_the_runner_claiming_first_wins_and_cancelling_first_blocks_the_claim(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    first, second = _add(rig, 1), _add(rig, 2)
    assert rig.store.claim(first.schedule_id, "a" * 32)
    out = data(await rig.call("cancel_scheduled", {"schedule_id": first.schedule_id}))
    assert out["status"] == "unchanged"
    await rig.call("cancel_scheduled", {"schedule_id": second.schedule_id})
    assert rig.store.claim(second.schedule_id, "b" * 32) is False
    assert _row(rig, second).state is ScheduleState.CANCELLED


async def test_cancel_a_finished_or_unknown_item_is_plain(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    item = _add(rig)
    await rig.call("cancel_scheduled", {"schedule_id": item.schedule_id})
    again = data(await rig.call("cancel_scheduled", {"schedule_id": item.schedule_id}))
    assert again["status"] == "unchanged" and again["message"] == t("sched.cancel_already_done", "en")
    missing = data(await rig.call("cancel_scheduled", {"schedule_id": "f" * 32}))
    assert missing["status"] == "unchanged" and missing["message"] == t("sched.not_found", "en")


async def test_a_bad_id_is_refused_by_the_schema(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    result = await rig.call("cancel_scheduled", {"schedule_id": "not-an-id"})
    assert result.is_error


# --- reschedule ---


async def test_reschedule_a_queued_item(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    item = _add(rig)
    out = data(
        await rig.call("reschedule_scheduled", {"schedule_id": item.schedule_id, "publish_at": NEW_WHEN})
    )
    assert out["status"] == "rescheduled" and out["when_utc"] == NEW_UTC
    assert out["when"] == "Sunday, November 22, 10:30 (America/Sao_Paulo)"
    row = _row(rig, item)
    assert (
        row.state is ScheduleState.QUEUED
        and row.scheduled_at == datetime(2026, 11, 22, 13, 30, tzinfo=UTC).timestamp()
    )
    assert row.schedule_id == item.schedule_id
    started = [e for e in _local_events(rig, "reschedule_scheduled") if e["event"] == "started"]
    assert started[0]["remote"] is False and started[0]["payload"]["publish_at_utc"] == NEW_UTC


async def test_reschedule_a_missed_item_queues_it_again(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    item = _add(rig, due_in=-9000)
    assert rig.store.mark_missed(item.schedule_id, "sched.missed")
    out = data(
        await rig.call("reschedule_scheduled", {"schedule_id": item.schedule_id, "publish_at": NEW_WHEN})
    )
    assert out["status"] == "rescheduled"
    row = _row(rig, item)
    assert row.state is ScheduleState.QUEUED and row.error_key is None


async def test_reschedule_keeps_the_spool_file(canary: str) -> None:
    ports = make_ports(FakeObjectStore(), Path.home(), HeadRecorder())
    rig = ScheduleToolRig(canary, ports)
    video = Path.home() / "clip.mp4"
    video.write_bytes(build_mp4(Spec()))
    queued = data(
        await rig.call(
            "schedule_reel",
            {
                "publish_at": "2026-11-21T09:00",
                "file_path": str(video),
                "caption": "c",
                "is_ai_generated": True,
            },
        )
    )
    before = _spool_names()
    out = data(
        await rig.call("reschedule_scheduled", {"schedule_id": queued["schedule_id"], "publish_at": NEW_WHEN})
    )
    assert out["status"] == "rescheduled" and _spool_names() == before and len(before) == 1


async def test_a_missed_reel_whose_video_is_gone_must_be_scheduled_again(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    item = _add(rig, due_in=-9000, tool="publish_reel_file")
    assert rig.store.mark_missed(item.schedule_id, "sched.missed")
    result = await rig.call("reschedule_scheduled", {"schedule_id": item.schedule_id, "publish_at": NEW_WHEN})
    assert result.is_error and t("sched.reschedule_spool_gone", "en") in text_of(result)
    assert _row(rig, item).state is ScheduleState.MISSED


async def test_reschedule_refuses_running_and_finished_items(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    running, done = _add(rig, 1), _add(rig, 2, due_in=-600)
    assert rig.store.claim(running.schedule_id, "a" * 32)
    assert rig.store.claim(done.schedule_id, "b" * 32)
    assert rig.store.finish(done.schedule_id, ScheduleState.PUBLISHED, media_id="1")
    for item in (running, done):
        out = data(
            await rig.call("reschedule_scheduled", {"schedule_id": item.schedule_id, "publish_at": NEW_WHEN})
        )
        assert out["status"] == "unchanged" and out["message"] == t("sched.reschedule_not_allowed", "en")
    missing = data(await rig.call("reschedule_scheduled", {"schedule_id": "f" * 32, "publish_at": NEW_WHEN}))
    assert missing["message"] == t("sched.not_found", "en")


async def test_the_new_time_is_validated_like_schedule_post(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    item = _add(rig)
    cases = {
        "soon": "sched.time_bad_format",
        "2026-11-19T09:00": "sched.time_too_soon",
        "2027-06-01T09:00": "sched.time_too_far",
    }
    for text, key in cases.items():
        result = await rig.call("reschedule_scheduled", {"schedule_id": item.schedule_id, "publish_at": text})
        assert result.is_error and t(key, "en") in text_of(result)
    assert _row(rig, item).scheduled_at == item.scheduled_at


async def test_reschedule_dry_run_shows_old_and_new_time(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    item = _add(rig)
    out = data(
        await rig.call(
            "reschedule_scheduled", {"schedule_id": item.schedule_id, "publish_at": NEW_WHEN, "dry_run": True}
        )
    )
    assert out["status"] == "dry_run"
    fields = out["preview"]["fields"]
    assert fields["old_when"] == "Friday, November 20, 10:00 (America/Sao_Paulo)"
    assert fields["when"] == "Sunday, November 22, 10:30 (America/Sao_Paulo)"
    assert _row(rig, item).scheduled_at == item.scheduled_at


async def test_reschedule_in_confirm_mode_needs_a_token_bound_to_the_id_and_the_time(canary: str) -> None:
    rig = ScheduleToolRig(canary, approval_mode="confirm")
    item = _add(rig)
    args = {"schedule_id": item.schedule_id, "publish_at": NEW_WHEN}
    first = data(await rig.call("reschedule_scheduled", args))
    assert first["status"] == "approval_required" and first["pending_id"]
    assert _row(rig, item).scheduled_at == item.scheduled_at
    token = rig.token_for(first["pending_id"])
    other_time = await rig.call(
        "reschedule_scheduled", {**args, "publish_at": "2026-11-23T10:30", "confirm_token": token}
    )
    assert other_time.is_error and t("write.token_changed", "en") in text_of(other_time)
    again = data(await rig.call("reschedule_scheduled", args))
    token = rig.token_for(again["pending_id"])
    done = data(await rig.call("reschedule_scheduled", {**args, "confirm_token": token}))
    assert done["status"] == "rescheduled"
    assert _row(rig, item).scheduled_at == datetime(2026, 11, 22, 13, 30, tzinfo=UTC).timestamp()
