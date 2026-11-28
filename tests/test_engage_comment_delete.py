"""delete_comment: one DELETE, final, local refusals, works on both login hosts."""

import respx

from feedhelm_mcp.i18n.catalog import t
from tests.fakes.engage_graph import comment_delete, comment_read
from tests.fakes.engage_tool_rig import EngageToolRig, data, text_of
from tests.fakes.graph_fixtures import error_body
from tests.fakes.publish_graph import IG, VERSION

CID = "17850000001"


async def test_listed_destructive_only_with_comments(canary: str) -> None:
    assert "delete_comment" not in {
        t_.name for t_ in await EngageToolRig(canary, write_capabilities=[]).tools()
    }
    tools = {t_.name: t_ for t_ in await EngageToolRig(canary).tools()}
    spec = tools["delete_comment"]
    assert spec.annotations is not None and spec.annotations.destructive_hint is True
    assert "final" in (spec.description or "") and "cannot be edited" in (spec.description or "")


async def test_one_delete(canary: str, fake_graph: respx.MockRouter) -> None:
    comment_read(fake_graph, CID)
    route = comment_delete(fake_graph, CID)
    out = data(await EngageToolRig(canary).call("delete_comment", {"comment_id": CID}))
    assert out["status"] == "done" and route.call_count == 1


async def test_not_success_is_unknown_with_one_delete(canary: str, fake_graph: respx.MockRouter) -> None:
    comment_read(fake_graph, CID)
    route = comment_delete(fake_graph, CID, answer={"success": False})
    result = await EngageToolRig(canary).call("delete_comment", {"comment_id": CID})
    assert result.is_error and t("write.outcome_unknown", "en") in text_of(result) and route.call_count == 1


async def test_missing_comment_is_a_plain_failure(canary: str, fake_graph: respx.MockRouter) -> None:
    comment_read(fake_graph, CID)
    comment_delete(fake_graph, CID, answer=error_body(100, 33), status=400)
    result = await EngageToolRig(canary).call("delete_comment", {"comment_id": CID})
    assert result.is_error and t("fix.not_found_or_no_access", "en") in text_of(result)


async def test_dry_run_shows_untrusted_text_and_the_final_warning(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    comment_read(get_only_graph, CID, text="y" * 500, username="someone")
    out = data(await EngageToolRig(canary).call("delete_comment", {"comment_id": CID, "dry_run": True}))
    fields = out["preview"]["fields"]
    assert fields["text"]["untrusted"] is True and len(fields["text"]["text"]) == 280
    assert fields["username"]["origin"] == "username" and fields["timestamp"].startswith("2026-")
    assert fields["warning"] == t("engage.delete_comment_is_final", "en")
    assert out["preview"]["carries_untrusted"] is True


async def test_live_media_is_refused_with_no_delete(canary: str, fake_graph: respx.MockRouter) -> None:
    comment_read(fake_graph, CID, product_type="LIVE")
    route = comment_delete(fake_graph, CID)
    result = await EngageToolRig(canary).call("delete_comment", {"comment_id": CID})
    assert result.is_error and route.call_count == 0


async def test_works_on_the_instagram_login_host(canary: str) -> None:
    with respx.mock(
        base_url="https://graph.instagram.com", assert_all_called=False, assert_all_mocked=True
    ) as router:
        comment_read(router, CID)
        route = comment_delete(router, CID)
        out = data(
            await EngageToolRig(canary, graph_host="graph.instagram.com").call(
                "delete_comment", {"comment_id": CID}
            )
        )
    assert out["status"] == "done" and route.call_count == 1 and IG and VERSION
