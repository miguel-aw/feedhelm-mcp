"""set_comment_hidden: one POST, honest read-back, local refusals."""

from urllib.parse import parse_qs

import httpx
import respx

from feedhelm_mcp.i18n.catalog import t
from tests.fakes.engage_graph import comment_read, hide_post
from tests.fakes.engage_tool_rig import EngageToolRig, data, text_of
from tests.fakes.publish_graph import VERSION

CID = "17850000001"


async def test_listed_only_with_comments_and_not_destructive(canary: str) -> None:
    assert "set_comment_hidden" not in {
        t_.name for t_ in await EngageToolRig(canary, write_capabilities=[]).tools()
    }
    tools = {t_.name: t_ for t_ in await EngageToolRig(canary).tools()}
    spec = tools["set_comment_hidden"]
    assert spec.annotations is not None and spec.annotations.destructive_hint is False
    assert "one comment at a time" in (spec.description or "")
    assert "not listed" in (spec.description or "") and "list_audit_log" in (spec.description or "")
    assert "[EXPERIMENTAL]" not in (spec.title or "")  # verified live 2026-11-24, both directions
    assert not {"edit_comment", "update_comment"} & set(tools)


async def test_hide_posts_once_and_reads_back(canary: str, fake_graph: respx.MockRouter) -> None:
    read = comment_read(fake_graph, CID, hidden=[False, True])
    post = hide_post(fake_graph, CID)
    out = data(await EngageToolRig(canary).call("set_comment_hidden", {"comment_id": CID, "hidden": True}))
    assert out["status"] == "done" and out["warnings"] == []
    assert (out["hidden"], out["read_back"]) == (True, "read")
    assert CID in out["message"] and "hidden=false" in out["message"]  # how to unhide
    assert post.call_count == 1 and read.call_count == 2
    sent = [e for e in EngageToolRig(canary).audit_events() if e["tool"] == "set_comment_hidden"]
    assert sent and sent[-1]["result_id"] == CID and "text" not in sent[-1]["payload"]
    assert parse_qs(post.calls[0].request.content.decode()) == {"hide": ["true"]}


async def test_unhide_sends_false(canary: str, fake_graph: respx.MockRouter) -> None:
    comment_read(fake_graph, CID, hidden=[True, False])
    post = hide_post(fake_graph, CID)
    out = data(await EngageToolRig(canary).call("set_comment_hidden", {"comment_id": CID, "hidden": False}))
    assert out["status"] == "done" and parse_qs(post.calls[0].request.content.decode()) == {"hide": ["false"]}
    assert (out["hidden"], out["read_back"]) == (False, "read")


async def test_read_back_mismatch_warns(canary: str, fake_graph: respx.MockRouter) -> None:
    comment_read(fake_graph, CID, hidden=[False, False])
    post = hide_post(fake_graph, CID)
    out = data(await EngageToolRig(canary).call("set_comment_hidden", {"comment_id": CID, "hidden": True}))
    assert out["status"] == "done" and post.call_count == 1
    assert t("engage.hide_not_confirmed", "en") in out["warnings"]
    assert out["hidden"] is False and out["read_back"] == "read"


async def test_failing_read_back_warns_but_write_stands(canary: str, fake_graph: respx.MockRouter) -> None:
    state = {"n": 0}

    def answer(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(
                200, json={"id": CID, "hidden": False, "media": {"media_product_type": "FEED"}}
            )
        raise httpx.ConnectError("down")

    fake_graph.get(f"/{VERSION}/{CID}").mock(side_effect=answer)
    post = hide_post(fake_graph, CID)
    out = data(await EngageToolRig(canary).call("set_comment_hidden", {"comment_id": CID, "hidden": True}))
    assert out["status"] == "done" and post.call_count == 1
    assert t("engage.hide_not_confirmed", "en") in out["warnings"]
    assert (out["hidden"], out["read_back"]) == (None, "unavailable")
    assert t("engage.hide_state_unread", "en") in out["message"]


async def test_state_not_returned_is_said_honestly(canary: str, fake_graph: respx.MockRouter) -> None:
    state = {"n": 0}

    def answer(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(
                200, json={"id": CID, "hidden": False, "media": {"media_product_type": "FEED"}}
            )
        return httpx.Response(200, json={"id": CID})

    fake_graph.get(f"/{VERSION}/{CID}").mock(side_effect=answer)
    post = hide_post(fake_graph, CID)
    out = data(await EngageToolRig(canary).call("set_comment_hidden", {"comment_id": CID, "hidden": True}))
    assert out["status"] == "done" and post.call_count == 1
    assert (out["hidden"], out["read_back"]) == (None, "not_returned")
    assert t("engage.hide_state_unread", "en") in out["message"]


async def test_answer_without_success_is_unknown_with_one_post(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    comment_read(fake_graph, CID)
    post = hide_post(fake_graph, CID, answer={"success": False})
    result = await EngageToolRig(canary).call("set_comment_hidden", {"comment_id": CID, "hidden": True})
    assert result.is_error and t("write.outcome_unknown", "en") in text_of(result)
    assert post.call_count == 1


async def test_dry_run_shows_state_and_untrusted_text(canary: str, get_only_graph: respx.MockRouter) -> None:
    comment_read(get_only_graph, CID, hidden=False, text="buy now")
    out = data(
        await EngageToolRig(canary).call(
            "set_comment_hidden", {"comment_id": CID, "hidden": True, "dry_run": True}
        )
    )
    fields = out["preview"]["fields"]
    assert (fields["current"], fields["requested"]) == ("visible", "hidden")
    assert fields["text"] == {"untrusted": True, "origin": "comment", "text": "buy now"}
    assert out["preview"]["carries_untrusted"] is True and out["preview"]["would_change"] is True


async def test_dry_run_already_in_state_would_not_post(canary: str, get_only_graph: respx.MockRouter) -> None:
    comment_read(get_only_graph, CID, hidden=True)
    out = data(
        await EngageToolRig(canary).call(
            "set_comment_hidden", {"comment_id": CID, "hidden": True, "dry_run": True}
        )
    )
    assert out["preview"]["would_change"] is False


async def test_live_media_is_refused_with_no_post(canary: str, fake_graph: respx.MockRouter) -> None:
    comment_read(fake_graph, CID, product_type="LIVE")
    post = hide_post(fake_graph, CID)
    result = await EngageToolRig(canary).call("set_comment_hidden", {"comment_id": CID, "hidden": True})
    assert (
        result.is_error and t("engage.live_not_supported", "en") in text_of(result) and post.call_count == 0
    )
