"""A Meta account lock stops the loop everywhere and survives a new process (AUTO-05, D-02)."""

import argparse
from dataclasses import replace
from pathlib import Path

import respx

from feedhelm_mcp.autoreply.gate import GateReason
from feedhelm_mcp.autoreply.model import InboxState
from feedhelm_mcp.autoreply.send import SendOutcome
from feedhelm_mcp.autoreply.tick import run_autoreply_pass
from feedhelm_mcp.cli import runner as cli_runner
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.runner import blocks
from feedhelm_mcp.scheduling.model import RunnerKey
from tests.fakes.autoreply_rig import OWN, AutoreplyRig, autoreply_rig
from tests.fakes.graph_fixtures import error_body, media_item_payload
from tests.fakes.publish_graph import IG, VERSION, recent_media_route

MEDIA = "17920000001"


def account(router: respx.MockRouter) -> None:
    router.get(f"/{VERSION}/{IG}").respond(200, json={"id": IG, "username": OWN, "media_count": 3})


async def lock_on_send(rig: AutoreplyRig) -> None:
    account(rig.router)
    recent_media_route(rig.router, [])
    thread = rig.thread()
    thread.mode = "locked"
    rig.matched()
    report = await run_autoreply_pass(rig.deps)
    assert report.send is SendOutcome.HALTED


async def test_a_lock_on_the_media_listing_persists_the_halt(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        account(fake_graph)
        fake_graph.get(f"/{VERSION}/{IG}/media").respond(400, json=error_body(200, 5258005))
        report = await run_autoreply_pass(rig.deps)
        assert report.poll_stopped == "halted"
        assert rig.base.store.runner_get(RunnerKey.HALTED_REASON) == "account_locked"


async def test_a_lock_on_a_comment_read_persists_the_halt(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        account(fake_graph)
        stamp = rig.wall_now().strftime("%Y-%m-%dT%H:%M:%S+0000")
        recent_media_route(fake_graph, [media_item_payload(id=MEDIA, comments_count=1, timestamp=stamp)])
        fake_graph.get(f"/{VERSION}/{MEDIA}/comments").respond(400, json=error_body(200, 5258005))
        await run_autoreply_pass(rig.deps)
        assert blocks.halted(rig.base.store)


async def test_a_lock_on_the_send_persists_the_halt_and_a_new_process_makes_no_graph_call(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        await lock_on_send(rig)
        assert blocks.halted(rig.base.store)
        calls = len(fake_graph.calls)
        rig.base.new_process()
        fresh = replace(rig.deps, store=rig.second_store(), guard=rig.base.stack.guard)
        report = await run_autoreply_pass(fresh)
        assert report.gate is GateReason.HALTED
        assert len(fake_graph.calls) == calls
        fresh.store.close()


async def test_runner_resume_clears_the_halt_and_the_pass_runs_again(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    other = None
    async with autoreply_rig(tmp_path, canary, fake_graph, autoreply_max_age_hours=168) as rig:
        await lock_on_send(rig)
        other = rig.thread("18000000200")
        rig.matched("18000000200", username_key="fan_two")
        assert (await run_autoreply_pass(rig.deps)).gate is GateReason.HALTED
        args = argparse.Namespace(config=None, env_file=None, lang="en", yes=True)
        assert cli_runner.cmd_runner_resume(args, Redactor()) == 0
        assert not blocks.halted(rig.base.store)
    # a new process: a fresh Graph client and guard over the same state folder
    async with autoreply_rig(tmp_path, canary, fake_graph, autoreply_max_age_hours=168) as again:
        again.advance(24 * 3600)  # the earlier intent and the interval are long past
        report = await run_autoreply_pass(again.deps)
        assert report.gate is None and report.send is SendOutcome.REPLIED and other.posts == 1
        assert again.state_of("18000000200") is InboxState.REPLIED
