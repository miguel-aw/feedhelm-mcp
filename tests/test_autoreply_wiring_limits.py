"""The new limits and screens inside the real pass: poll, tick, send gate, status line, tool notice."""

from datetime import timedelta
from pathlib import Path

import pytest
import respx

from feedhelm_mcp.autoreply.model import InboxState, NeedsHuman, SkipReason
from feedhelm_mcp.autoreply.poll import run_poll
from feedhelm_mcp.autoreply.tick import run_autoreply_pass
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.tools.comment_inbox import LIST_DESCRIPTION, REPLY_POLICY
from tests.fakes.autoreply_cli import CliEnv, make_env, run
from tests.fakes.autoreply_rig import OWN, autoreply_rig
from tests.fakes.engage_graph import comment_payload, comments_list
from tests.fakes.graph_fixtures import media_item_payload
from tests.fakes.publish_graph import IG, VERSION, recent_media_route
from tests.test_autoreply_cli import _enable, _out
from tests.test_autoreply_tick import account, feed

MEDIA = "17920000001"


async def test_poll_parks_sensitive_comments_even_with_a_link_and_still_skips_plain_links(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        stamp = (rig.wall_now() - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S+0000")
        recent_media_route(fake_graph, [media_item_payload(id=MEDIA, comments_count=3, timestamp=stamp)])
        at = rig.wall_now() - timedelta(minutes=2)
        nested = [comment_payload("18000000499", text="a nested reply", username="fan_nine", at=at)]
        comments_list(
            fake_graph,
            MEDIA,
            [
                comment_payload("18000000401", text="kill myself https://x.example", at=at),
                comment_payload("18000000402", text="see https://x.example", username="fan_two", at=at),
                comment_payload("18000000403", text="nice", username="fan_three", at=at, replies=nested),
            ],
        )
        report = await run_poll(rig.deps)
        assert report.ingested == 3 and report.needs_human == 1 and rig.store.count_rows() == 3
        first = rig.store.get("18000000401")
        assert first is not None and first.state is InboxState.WAITING
        assert first.reason == f"needs_human:{NeedsHuman.CRISIS.value}"
        second = rig.store.get("18000000402")
        assert second is not None and second.reason == SkipReason.HAS_LINK.value
        assert rig.store.get("18000000499") is None  # depth: replies are never collected


async def test_a_full_pass_never_replies_to_a_sensitive_comment_and_digest_counts_it(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        account(fake_graph)
        feed(rig, [("18000000411", "thanks, send nudes", "fan_one"), ("18000000412", "thank you", "fan_two")])
        report = await run_autoreply_pass(rig.deps)
        assert report.matched == 1 and report.send is not None
        posts = [c for c in fake_graph.calls if c.request.method == "POST"]
        assert len(posts) == 1 and "18000000412" in str(posts[0].request.url)
        flagged = rig.store.get("18000000411")
        assert flagged is not None and flagged.state is InboxState.WAITING
        assert rig.store.counts(0).needs_human == 1


async def test_a_matched_row_that_turns_out_sensitive_goes_back_to_the_person_before_sending(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        account(fake_graph)
        recent_media_route(fake_graph, [])
        rig.store.ingest(
            comment_id="18000000421",
            media_id=MEDIA,
            ig_user_id=rig.deps.ig_user_id,
            username_key="fan_one",
            text="thanks, I will end my life",
            commented_at=rig.now - 100,
            state=InboxState.WAITING,
        )
        assert rig.store.set_matched("18000000421", "thanks", "0" * 64, "Thank you!")
        await run_autoreply_pass(rig.deps)
        row = rig.store.get("18000000421")
        assert row is not None and row.state is InboxState.WAITING and row.draft_text is None
        assert row.reason == f"needs_human:{NeedsHuman.CRISIS.value}"
        assert not [c for c in fake_graph.calls if c.request.method == "POST"]


async def test_two_comments_by_one_person_on_one_post_get_one_reply(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        account(fake_graph)
        feed(rig, [("18000000431", "thanks a lot", "fan_one"), ("18000000432", "thank you again", "fan_one")])
        first = await run_autoreply_pass(rig.deps)
        rig.advance(3 * 3600)
        second = await run_autoreply_pass(rig.deps)
        assert first.send is not None and second.send is None
        assert sum(1 for c in fake_graph.calls if c.request.method == "POST") == 1


def test_the_tool_text_and_the_catalog_policy_say_the_same_in_english() -> None:
    assert t("autoreply.reply_policy", "en") == REPLY_POLICY
    assert REPLY_POLICY in LIST_DESCRIPTION
    assert "988" not in REPLY_POLICY


def test_status_prints_the_limits_in_force(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env: CliEnv = make_env(monkeypatch, tmp_path)
    _enable(monkeypatch, env)
    capsys.readouterr()
    _, go = run(monkeypatch, env, "status")
    assert go() == 0
    text = _out(capsys)
    assert t("autoreply.cli.status.limits", "en", post=1, day=1, week=3, total=5, cooldown=24) in text


_ = (OWN, IG, VERSION)
