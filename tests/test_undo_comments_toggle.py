"""set_comments_enabled: one POST, a read-back of the state, permissions named per login."""

import httpx
import pytest
import respx

from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, EXPERIMENTAL_TITLE
from tests.fakes.graph_fixtures import error_body
from tests.fakes.publish_graph import VERSION
from tests.fakes.publish_tool_rig import PublishToolRig, data, text_of

MID = "17920000001"


def _rig(canary: str, **overrides: object) -> PublishToolRig:
    return PublishToolRig(canary, with_undo=True, write_capabilities=["comments"], **overrides)


def _post(router: respx.MockRouter, status: int = 200, body: object = None) -> respx.Route:
    return router.post(f"/{VERSION}/{MID}").respond(
        status, json=body if body is not None else {"success": True}
    )


def _get(router: respx.MockRouter, value: object) -> respx.Route:
    body: dict[str, object] = {"id": MID}
    if value is not None:
        body["is_comment_enabled"] = value
    return router.get(f"/{VERSION}/{MID}").respond(200, json=body)


def _form(route: respx.Route) -> dict[str, str]:
    raw = route.calls[0].request.content.decode()
    return dict(pair.split("=", 1) for pair in raw.split("&"))


@pytest.mark.parametrize(("enabled", "wire"), [(False, "false"), (True, "true")])
async def test_one_post_with_the_right_body_then_one_read_back(
    canary: str, fake_graph: respx.MockRouter, enabled: bool, wire: str
) -> None:
    post = _post(fake_graph)
    get = _get(fake_graph, enabled)
    out = data(await _rig(canary).call("set_comments_enabled", {"media_id": MID, "enabled": enabled}))
    assert out["status"] == "done" and out["warnings"] == []
    assert post.call_count == 1 and _form(post) == {"comment_enabled": wire}
    assert get.call_count == 1 and get.calls[0].request.url.params["fields"] == "is_comment_enabled"


async def test_a_read_back_mismatch_warns(canary: str, fake_graph: respx.MockRouter) -> None:
    _post(fake_graph)
    _get(fake_graph, True)
    out = data(await _rig(canary).call("set_comments_enabled", {"media_id": MID, "enabled": False}))
    assert out["status"] == "done"
    assert t("publish.comments_toggle_not_confirmed", "en") in out["warnings"]


async def test_a_missing_field_in_the_read_back_warns(canary: str, fake_graph: respx.MockRouter) -> None:
    _post(fake_graph)
    _get(fake_graph, None)
    out = data(await _rig(canary).call("set_comments_enabled", {"media_id": MID, "enabled": False}))
    assert t("publish.comments_toggle_not_confirmed", "en") in out["warnings"]


async def test_a_failing_read_back_warns_but_the_write_stands(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    post = _post(fake_graph)
    fake_graph.get(f"/{VERSION}/{MID}").mock(side_effect=httpx.ConnectError("down"))
    out = data(await _rig(canary).call("set_comments_enabled", {"media_id": MID, "enabled": False}))
    assert out["status"] == "done" and post.call_count == 1
    assert t("publish.comments_toggle_not_confirmed", "en") in out["warnings"]


async def test_dry_run_reads_the_current_state_and_posts_nothing(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    get = _get(get_only_graph, True)
    out = data(
        await _rig(canary).call("set_comments_enabled", {"media_id": MID, "enabled": False, "dry_run": True})
    )
    fields = out["preview"]["fields"]
    assert out["status"] == "dry_run" and fields["current"] == "on" and fields["requested"] == "off"
    assert get.call_count == 1 and get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]


async def test_dry_run_with_an_unreadable_state_says_unknown(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    _get(get_only_graph, None)
    out = data(
        await _rig(canary).call("set_comments_enabled", {"media_id": MID, "enabled": True, "dry_run": True})
    )
    assert out["preview"]["fields"]["current"] == "unknown"


@pytest.mark.parametrize(
    ("host", "name"),
    [
        ("graph.facebook.com", "instagram_manage_comments"),
        ("graph.instagram.com", "instagram_business_manage_comments"),
    ],
)
async def test_a_permission_error_names_the_permission_per_login(canary: str, host: str, name: str) -> None:
    with respx.mock(base_url=f"https://{host}", assert_all_called=False, assert_all_mocked=True) as router:
        post = _post(router, 403, error_body(10))
        out = await _rig(canary, graph_host=host).call(
            "set_comments_enabled", {"media_id": MID, "enabled": False}
        )
    assert out.is_error and name in text_of(out)
    assert post.call_count == 1  # never retried


async def test_listing_labels_and_flags(canary: str) -> None:
    on = {t_.name: t_ for t_ in await _rig(canary).tools()}
    off = {
        t_.name for t_ in await PublishToolRig(canary, with_undo=True, write_capabilities=["delete"]).tools()
    }
    assert "set_comments_enabled" in on and "set_comments_enabled" not in off
    tool = on["set_comments_enabled"]
    assert EXPERIMENTAL_TITLE in (tool.title or "") and EXPERIMENTAL in (tool.description or "")
    assert tool.annotations is not None and tool.annotations.destructive_hint is False
    assert set(tool.input_schema["required"]) == {"media_id", "enabled"}
    assert "default" not in tool.input_schema["properties"]["enabled"]


async def test_audit_has_started_and_done(canary: str, fake_graph: respx.MockRouter) -> None:
    _post(fake_graph)
    _get(fake_graph, False)
    rig = _rig(canary)
    await rig.call("set_comments_enabled", {"media_id": MID, "enabled": False})
    assert [e["event"] for e in rig.audit_events()] == ["started", "done"]


async def test_confirm_mode_needs_a_token(canary: str, fake_graph: respx.MockRouter) -> None:
    post = _post(fake_graph)
    _get(fake_graph, False)
    rig = _rig(canary, approval_mode="confirm")
    pending = data(await rig.call("set_comments_enabled", {"media_id": MID, "enabled": False}))
    assert pending["status"] == "approval_required" and post.call_count == 0
    args = {"media_id": MID, "enabled": False, "confirm_token": rig.token_for(pending["pending_id"])}
    assert data(await rig.call("set_comments_enabled", args))["status"] == "done"
    assert post.call_count == 1
