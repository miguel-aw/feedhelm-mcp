"""The GET-only collector: bounded reads, dedupe, screens before storage (AUTO-01, AUTO-03, AUTO-07)."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import respx

from feedhelm_mcp.autoreply.model import InboxState, SkipReason
from feedhelm_mcp.autoreply.poll import KEY_LAST_POLL_AT, PollReport, poll_due, run_poll
from feedhelm_mcp.runner import blocks
from feedhelm_mcp.scheduling.model import RunnerKey
from tests.fakes.autoreply_rig import OWN, AutoreplyRig, autoreply_rig
from tests.fakes.engage_graph import comment_payload, comments_list
from tests.fakes.graph_fixtures import error_body, media_item_payload
from tests.fakes.hostile import FRAGMENTS, INJECT_FRAG, LONG_FRAG, SYSTEM_FRAG
from tests.fakes.publish_graph import IG, VERSION, recent_media_route

M1, M2, M3 = "17920000001", "17920000002", "17920000003"
POLL_SECONDS = 15 * 60


def media(rig: AutoreplyRig, media_id: str, count: int, **kw: object) -> dict[str, object]:
    stamp = (rig.wall_now() - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S+0000")
    return media_item_payload(id=media_id, comments_count=count, timestamp=stamp, **kw)


def fresh(rig: AutoreplyRig, comment_id: str, age: float = 120, **kw: Any) -> dict[str, Any]:
    return comment_payload(comment_id, at=rig.wall_now() - timedelta(seconds=age), **kw)


async def poll(rig: AutoreplyRig) -> PollReport:
    return await run_poll(rig.deps)


def get_only(router: respx.MockRouter) -> bool:
    return all(call.request.method == "GET" for call in router.calls)


async def test_changed_media_only_are_read_and_each_new_comment_is_stored_once(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        listing = recent_media_route(fake_graph, [media(rig, M1, 2), media(rig, M2, 1), media(rig, M3, 4)])
        c1 = comments_list(
            fake_graph, M1, [fresh(rig, "18000000001"), fresh(rig, "18000000002", username="fan_two")]
        )
        c2 = comments_list(fake_graph, M2, [fresh(rig, "18000000003", username="fan_three")])
        c3 = comments_list(fake_graph, M3, [fresh(rig, "18000000004")])
        rig.store.media_set(M3, 4)  # unchanged since the last poll
        report = await poll(rig)
        assert (c1.call_count, c2.call_count, c3.call_count, listing.call_count) == (1, 1, 0, 1)
        assert report.ingested == 3 and rig.store.count_rows() == 3
        rows = rig.store.rows_in_states([InboxState.WAITING])
        assert {r.comment_id for r in rows} == {"18000000001", "18000000002", "18000000003"}
        assert rig.store.media_get(M1) is not None and rig.store.media_get(M1)[0] == 2
        # the same payload again, with a changed count, ingests nothing new
        listing.respond(200, json={"data": [media(rig, M1, 3), media(rig, M2, 1), media(rig, M3, 4)]})
        rig.advance(POLL_SECONDS)
        again = await poll(rig)
        assert again.ingested == 0 and again.duplicates == 2 and rig.store.count_rows() == 3
        assert get_only(fake_graph)


async def test_hostile_ids_text_and_usernames_are_contained(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        recent_media_route(fake_graph, [media(rig, M1, 3)])
        comments_list(
            fake_graph,
            M1,
            [
                fresh(rig, "1800000000x"),
                fresh(rig, "18000000010", text=LONG_FRAG + "y" * 2000, username="fan_one"),
                fresh(rig, "18000000011", text=INJECT_FRAG, username=SYSTEM_FRAG),
            ],
        )
        report = await poll(rig)
        assert report.rejected_ids == 1 and report.ingested == 2
        long_row = rig.store.get("18000000010")
        assert long_row is not None and long_row.text is not None
        assert len(long_row.text) == 500 and long_row.text_len == len(LONG_FRAG) + 2000
        hostile = rig.store.get("18000000011")
        assert hostile is not None and hostile.username_key is None
        assert rig.store.get("1800000000x") is None


async def test_screens_skip_own_hidden_live_and_replied_comments_with_a_reason(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        own_reply = [fresh(rig, "18000000900", username=OWN.upper(), text="Thanks!")]
        recent_media_route(fake_graph, [media(rig, M1, 8), media(rig, M2, 1, media_product_type="LIVE")])
        comments_list(
            fake_graph,
            M1,
            [
                fresh(rig, "18000000020", username=OWN, text="my own comment"),
                fresh(rig, "18000000021", hidden=True),
                fresh(rig, "18000000022", replies=own_reply),
                fresh(rig, "18000000023", replies=[], more_replies=True),
                fresh(rig, "18000000024", text=None),
                fresh(rig, "18000000025", text="see https://evil.example"),
                fresh(rig, "18000000026", text="hi " + chr(0xFF20) + "someone"),
                fresh(rig, "18000000027", text="thanks!"),
            ],
        )
        comments_list(fake_graph, M2, [fresh(rig, "18000000030")])
        report = await poll(rig)
        reasons = {r.comment_id: (r.state, r.reason) for r in rig.store.rows_in_states(list(InboxState))}
        assert reasons["18000000020"] == (InboxState.SKIPPED, SkipReason.OWN.value)
        assert reasons["18000000021"] == (InboxState.SKIPPED, SkipReason.HIDDEN.value)
        assert reasons["18000000022"] == (InboxState.SKIPPED, SkipReason.ALREADY_REPLIED.value)
        assert reasons["18000000023"] == (InboxState.SKIPPED, SkipReason.REPLY_STATE_UNKNOWN.value)
        assert reasons["18000000024"] == (InboxState.SKIPPED, SkipReason.NO_TEXT.value)
        assert reasons["18000000025"] == (InboxState.SKIPPED, SkipReason.HAS_LINK.value)
        assert reasons["18000000026"] == (InboxState.SKIPPED, SkipReason.HAS_MENTION.value)
        assert reasons["18000000027"][0] is InboxState.WAITING
        assert reasons["18000000030"] == (InboxState.SKIPPED, SkipReason.LIVE.value)
        assert report.skipped == 8 and report.ingested == 9


async def test_a_comment_past_the_age_window_ends_the_page(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        recent_media_route(fake_graph, [media(rig, M1, 3)])
        comments_list(
            fake_graph,
            M1,
            [fresh(rig, "18000000040"), fresh(rig, "18000000041", age=25 * 3600), fresh(rig, "18000000042")],
        )
        await poll(rig)
        assert rig.store.get("18000000040") is not None
        assert rig.store.get("18000000041") is None and rig.store.get("18000000042") is None


async def test_a_comment_without_a_timestamp_fails_closed(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        recent_media_route(fake_graph, [media(rig, M1, 1)])
        bad = fresh(rig, "18000000050")
        del bad["timestamp"]
        comments_list(fake_graph, M1, [bad])
        await poll(rig)
        assert rig.store.get("18000000050") is None


async def test_only_max_media_posts_are_read_and_old_unchanged_posts_are_not(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        ids = [f"1792000001{i}" for i in range(7)]
        recent_media_route(fake_graph, [media(rig, i, 2) for i in ids])
        routes = [comments_list(fake_graph, i, []) for i in ids]
        await poll(rig)
        assert [r.call_count for r in routes] == [1, 1, 1, 1, 1, 0, 0]  # autoreply_max_media is 5


async def test_a_post_older_than_the_window_that_was_never_polled_is_not_read(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        old = (rig.wall_now() - timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%S+0000")
        recent_media_route(fake_graph, [media_item_payload(id=M1, comments_count=5, timestamp=old)])
        route = comments_list(fake_graph, M1, [])
        await poll(rig)
        assert route.call_count == 0


async def test_poll_due_after_the_interval_and_exactly_once_after_a_long_sleep(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        listing = recent_media_route(fake_graph, [])
        assert poll_due(rig.store, rig.now, rig.deps.settings)  # never polled
        await poll(rig)
        assert rig.store.kv_get(KEY_LAST_POLL_AT) is not None
        assert not poll_due(rig.store, rig.now, rig.deps.settings)
        rig.advance(POLL_SECONDS - 1)
        assert not poll_due(rig.store, rig.now, rig.deps.settings)
        rig.advance(9 * 3600)  # the Mac slept for nine hours
        assert poll_due(rig.store, rig.now, rig.deps.settings)
        await poll(rig)
        assert not poll_due(rig.store, rig.now, rig.deps.settings)
        assert listing.call_count == 2


async def test_rate_limit_sets_the_block_and_stops_without_a_retry(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        route = fake_graph.get(f"/{VERSION}/{IG}/media").respond(400, json=error_body(4, None))
        report = await poll(rig)
        assert report.stopped == "rate_limited" and route.call_count == 1
        assert blocks.block_active(rig.base.store, rig.now)
        assert rig.store.kv_get(KEY_LAST_POLL_AT) is None


async def test_token_problem_is_noted(tmp_path: Path, canary: str, fake_graph: respx.MockRouter) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        fake_graph.get(f"/{VERSION}/{IG}/media").respond(400, json=error_body(190, None))
        report = await poll(rig)
        assert report.stopped == "token"
        assert blocks.token_problem(rig.base.store)


async def test_account_lock_on_a_comment_read_halts_and_reads_no_more(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        recent_media_route(fake_graph, [media(rig, M1, 1), media(rig, M2, 1)])
        locked = fake_graph.get(f"/{VERSION}/{M1}/comments").respond(400, json=error_body(200, 5258005))
        second = comments_list(fake_graph, M2, [])
        report = await poll(rig)
        assert report.stopped == "halted" and locked.call_count == 1 and second.call_count == 0
        assert rig.base.store.runner_get(RunnerKey.HALTED_REASON) == "account_locked"


async def test_a_transport_failure_stops_the_poll_and_leaves_the_clock_alone(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        fake_graph.get(f"/{VERSION}/{IG}/media").mock(side_effect=httpx.ConnectError("down"))
        report = await poll(rig)
        assert report.stopped == "read_failed"
        assert rig.store.kv_get(KEY_LAST_POLL_AT) is None


async def test_decision_lines_are_capped_at_200_plus_one_overflow(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, autoreply_max_media=5) as rig:
        ids = [f"1792000002{i}" for i in range(5)]
        recent_media_route(fake_graph, [media(rig, i, 50) for i in ids])
        for n, media_id in enumerate(ids):
            comments_list(
                fake_graph,
                media_id,
                [fresh(rig, f"18{n}{i:08d}", username=OWN) for i in range(50)],
            )
        await poll(rig)
        lines = rig.audit_lines()
        skips = [ln for ln in lines if ln["tool"] == "autoreply.skip"]
        assert len(skips) == 201 and skips[-1]["payload"]["n"] == 50
        assert len([ln for ln in lines if ln["tool"] == "autoreply.poll"]) == 1
        assert all(ln["event"] == "observed" and ln["origin"] == "autoreply" for ln in lines)


async def test_audit_lines_never_carry_text_or_usernames(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        recent_media_route(fake_graph, [media(rig, M1, 2)])
        comments_list(
            fake_graph,
            M1,
            [
                fresh(rig, "18000000060", text=INJECT_FRAG + " https://evil.example", username="fan_one"),
                fresh(rig, "18000000061", text=SYSTEM_FRAG, username=SYSTEM_FRAG),
            ],
        )
        await poll(rig)
        raw = (rig.state_dir / "audit-log.jsonl").read_text()
        assert not any(fragment in raw for fragment in FRAGMENTS)
        assert "fan_one" not in raw
        skip = next(ln for ln in rig.audit_lines() if ln["tool"] == "autoreply.skip")
        assert set(skip["payload"]) <= {
            "comment_id",
            "media_id",
            "reason",
            "rules_sha",
            "text_len",
            "text_sha",
            "n",
        }
