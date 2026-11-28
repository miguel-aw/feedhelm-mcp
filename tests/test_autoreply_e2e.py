"""End to end over the real MCP protocol: enable (fake), poll (respx), one rule reply, then the inbox."""

from pathlib import Path

import respx

from feedhelm_mcp.autoreply.digest import build
from feedhelm_mcp.autoreply.send import SendOutcome
from feedhelm_mcp.autoreply.tick import run_autoreply_pass
from feedhelm_mcp.i18n.catalog import t
from tests.fakes.autoreply_rig import OWN, autoreply_rig
from tests.fakes.autoreply_tool_rig import AutoreplyToolRig
from tests.fakes.engage_graph import comment_payload, comments_list
from tests.fakes.graph_fixtures import media_item_payload
from tests.fakes.publish_graph import IG, VERSION, recent_media_route
from tests.fakes.schedule_tool_rig import data

MEDIA = "17920000001"


async def test_a_rule_reply_goes_out_once_and_the_inbox_and_digest_tell_the_story(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        fake_graph.get(f"/{VERSION}/{IG}").respond(200, json={"id": IG, "username": OWN, "media_count": 3})
        stamp = rig.wall_now().strftime("%Y-%m-%dT%H:%M:%S+0000")
        recent_media_route(fake_graph, [media_item_payload(id=MEDIA, comments_count=2, timestamp=stamp)])
        thanks = comment_payload("18000000301", text="thanks so much!", username="fan_one", at=rig.wall_now())
        question = comment_payload(
            "18000000302", text="where is this place?", username="fan_two", at=rig.wall_now()
        )
        comments_list(fake_graph, MEDIA, [thanks, question])
        rig.thread("18000000301")
        rig.thread("18000000302")

        report = await run_autoreply_pass(rig.deps)
        assert report.send is SendOutcome.REPLIED
        posts = [c for c in fake_graph.calls if c.request.method == "POST"]
        assert len(posts) == 1

        tools = AutoreplyToolRig(rig)
        everything = data(await tools.call("list_comment_inbox", {"state": "all"}))
        states = {i["comment_id"]: i["state"] for i in everything["items"]}
        assert states == {"18000000301": "replied", "18000000302": "waiting"}
        waiting = data(await tools.call("list_comment_inbox", {}))
        assert [i["comment_id"] for i in waiting["items"]] == ["18000000302"]
        key, fields = build(rig.store.counts(rig.now - 86400))
        assert waiting["digest"] == t(key, "en", **fields)
        assert (fields["new"], fields["answered"], fields["waiting"]) == (2, 1, 1)
        # the assistant's own reply path is still the existing guarded tool: nothing new can send
        names = {x.name for x in await tools.tools()}
        assert "reply_to_comment" in names
        assert len([c for c in fake_graph.calls if c.request.method == "POST"]) == 1
