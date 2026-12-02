"""respond_to_collaboration_invite: own capability, dry run, one POST, approval per invitation."""

from urllib.parse import parse_qs

import respx

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.tools.descriptions import APPROVAL_NOTICE, EXPERIMENTAL, WRITE, WRITE_PROVENANCE_NOTICE
from tests.fakes.discovery_payloads import invites_payload
from tests.fakes.engage_tool_rig import EngageToolRig, data, text_of
from tests.fakes.graph_fixtures import error_body, hostile_texts
from tests.fakes.publish_graph import IG, VERSION

TOOL = "respond_to_collaboration_invite"
MEDIA = "18078920227752107"
OTHER = "17938817952064413"
LIST = f"/{VERSION}/{IG}/collaboration_invites"


def _rig(canary: str, **overrides: object) -> EngageToolRig:
    return EngageToolRig(canary, write_capabilities=["collaboration"], **overrides)


def _post(router: respx.MockRouter, answer: object = None, status: int = 200) -> respx.Route:
    return router.post(LIST).respond(status, json={"success": True} if answer is None else answer)


def _non_get(router: respx.MockRouter) -> list[object]:
    return [c for c in router.calls if c.request.method != "GET"]


async def test_off_by_default_and_listed_only_with_its_capability(canary: str) -> None:
    for caps in ([], ["comments", "publish", "messages", "delete"]):
        names = {t_.name for t_ in await EngageToolRig(canary, write_capabilities=caps).tools()}
        assert TOOL not in names, caps
    tools = {t_.name: t_ for t_ in await _rig(canary).tools()}
    spec = tools[TOOL]
    assert (spec.title or "").startswith("[EXPERIMENTAL]")
    description = spec.description or ""
    assert description.startswith(EXPERIMENTAL)
    for fragment in (WRITE, UNTRUSTED_NOTICE, WRITE_PROVENANCE_NOTICE, APPROVAL_NOTICE):
        assert fragment in description
    assert spec.annotations is not None
    assert spec.annotations.read_only_hint is False and spec.annotations.idempotent_hint is False


async def test_accept_sends_one_post_with_the_documented_shape(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    fake_graph.get(LIST).respond(200, json=invites_payload())
    post = _post(fake_graph)
    out = data(await _rig(canary).call(TOOL, {"media_id": MEDIA, "accept": True}))
    assert out["status"] == "done" and out["result_id"] == MEDIA
    assert post.call_count == 1
    assert parse_qs(post.calls[0].request.content.decode()) == {"media_id": [MEDIA], "accept": ["true"]}
    assert not post.calls[0].request.url.params  # nothing in the address, only the form body


async def test_decline_sends_false(canary: str, fake_graph: respx.MockRouter) -> None:
    fake_graph.get(LIST).respond(200, json=invites_payload())
    post = _post(fake_graph)
    out = data(await _rig(canary).call(TOOL, {"media_id": OTHER, "accept": False}))
    assert out["status"] == "done"
    assert parse_qs(post.calls[0].request.content.decode()) == {"media_id": [OTHER], "accept": ["false"]}


async def test_dry_run_reads_only_and_shows_the_invitation_as_untrusted(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    get_only_graph.get(LIST).respond(200, json=invites_payload())
    out = data(await _rig(canary).call(TOOL, {"media_id": MEDIA, "accept": True, "dry_run": True}))
    assert out["status"] == "dry_run"
    fields = out["preview"]["fields"]
    assert fields["media_id"] == MEDIA and fields["answer"] == "accept"
    assert fields["invited_by"] == {"untrusted": True, "origin": "username", "text": "katrina_example"}
    assert fields["caption"]["untrusted"] is True
    assert out["preview"]["carries_untrusted"] is True


async def test_an_id_that_is_not_pending_is_refused_with_no_post(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    fake_graph.get(LIST).respond(200, json=invites_payload())
    post = _post(fake_graph)
    result = await _rig(canary).call(TOOL, {"media_id": "17999999999", "accept": True})
    assert result.is_error and t("tool.collaboration.invite_not_found", "en") in text_of(result)
    assert post.call_count == 0 and _non_get(fake_graph) == []


async def test_bad_input_and_instagram_login_send_nothing(canary: str, fake_graph: respx.MockRouter) -> None:
    rig = _rig(canary)
    for bad in ("abc", "1;2", "1 2", ""):
        assert (await rig.call(TOOL, {"media_id": bad, "accept": True})).is_error
    assert (await rig.call(TOOL, {"media_id": MEDIA, "accept": "maybe"})).is_error
    assert (await rig.call(TOOL, {"media_id": MEDIA})).is_error
    assert len(fake_graph.calls) == 0
    with respx.mock(
        base_url="https://graph.instagram.com", assert_all_called=False, assert_all_mocked=True
    ) as router:
        result = await _rig(canary, graph_host="graph.instagram.com").call(
            TOOL, {"media_id": MEDIA, "accept": True}
        )
        assert result.is_error and t("tool.discovery.facebook_login_only", "en") in text_of(result)
        assert len(router.calls) == 0


async def test_answer_without_success_is_unknown_with_one_post(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    fake_graph.get(LIST).respond(200, json=invites_payload())
    post = _post(fake_graph, answer={"success": False})
    result = await _rig(canary).call(TOOL, {"media_id": MEDIA, "accept": True})
    assert result.is_error and t("write.outcome_unknown", "en") in text_of(result)
    assert post.call_count == 1


async def test_meta_refusal_is_plain_and_never_retried(canary: str, fake_graph: respx.MockRouter) -> None:
    fake_graph.get(LIST).respond(200, json=invites_payload())
    post = _post(fake_graph, answer=error_body(10), status=403)
    result = await _rig(canary).call(TOOL, {"media_id": MEDIA, "accept": True})
    assert result.is_error and "instagram_basic" in text_of(result)
    assert post.call_count == 1


async def test_same_answer_twice_is_a_duplicate_but_the_other_answer_posts(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    fake_graph.get(LIST).respond(200, json=invites_payload())
    post = _post(fake_graph)
    rig = _rig(canary)
    first = data(await rig.call(TOOL, {"media_id": MEDIA, "accept": True}))
    second = data(await rig.call(TOOL, {"media_id": MEDIA, "accept": True}))
    third = data(await rig.call(TOOL, {"media_id": MEDIA, "accept": False}))
    assert (first["status"], second["status"], third["status"]) == ("done", "duplicate", "done")
    assert post.call_count == 2


async def test_confirm_mode_needs_a_code_tied_to_this_invitation_and_answer(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    fake_graph.get(LIST).respond(200, json=invites_payload())
    post = _post(fake_graph)
    rig = _rig(canary, approval_mode="confirm")
    first = data(await rig.call(TOOL, {"media_id": MEDIA, "accept": True}))
    assert first["status"] == "approval_required" and first["pending_id"]
    assert post.call_count == 0
    token = rig.token_for(first["pending_id"])
    # the same code does not work for another invitation or the other answer
    other_invite = await rig.call(TOOL, {"media_id": OTHER, "accept": True, "confirm_token": token})
    other_answer = await rig.call(TOOL, {"media_id": MEDIA, "accept": False, "confirm_token": token})
    assert other_invite.is_error and other_answer.is_error and post.call_count == 0
    done = data(await rig.call(TOOL, {"media_id": MEDIA, "accept": True, "confirm_token": token}))
    assert done["status"] == "done" and post.call_count == 1


async def test_hostile_invitation_text_cannot_drive_the_call(
    canary: str, meta_like_canary: str, fake_graph: respx.MockRouter
) -> None:
    texts = hostile_texts(meta_like_canary)
    rows = [{"media_id": MEDIA, "media_owner_username": texts[2][:40], "caption": "\n".join(texts)}]
    fake_graph.get(LIST).respond(200, json={"data": rows})
    post = _post(fake_graph)
    rig = _rig(canary, approval_mode="confirm")
    out = data(await rig.call(TOOL, {"media_id": MEDIA, "accept": True, "dry_run": True}))
    assert out["preview"]["fields"]["caption"]["untrusted"] is True
    assert chr(0x202E) not in str(out)
    assert rig.tainted() is True
    refused = await rig.call(TOOL, {"media_id": MEDIA, "accept": True, "confirm_token": "FAKE-TOKEN-1234"})
    assert refused.is_error and post.call_count == 0


async def test_audit_log_has_ids_and_no_invitation_text(canary: str, fake_graph: respx.MockRouter) -> None:
    fake_graph.get(LIST).respond(200, json=invites_payload())
    _post(fake_graph)
    rig = _rig(canary)
    await rig.call(TOOL, {"media_id": MEDIA, "accept": True})
    events = [e for e in rig.audit_events() if e.get("tool") == TOOL]
    assert events and events[-1]["result_id"] == MEDIA
    assert "Making memories" not in str(events) and "katrina" not in str(events)
