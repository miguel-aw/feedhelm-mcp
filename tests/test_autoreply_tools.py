"""list_comment_inbox and mark_comment_handled: stranger text only as untrusted data, nothing can send."""

import ast
from pathlib import Path
from typing import Any

import respx

from feedhelm_mcp.autoreply.digest import DigestCounts, build
from feedhelm_mcp.autoreply.model import InboxState
from feedhelm_mcp.autoreply.paths import autoreply_dir
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.tools.descriptions import APPROVAL_NOTICE, EXPERIMENTAL, WRITE_PROVENANCE_NOTICE
from tests.fakes.autoreply_rig import AutoreplyRig, autoreply_rig
from tests.fakes.autoreply_tool_rig import AutoreplyToolRig
from tests.fakes.hostile import FAKE_TOKEN, INJECT_FRAG, REPLY_FRAG, SYSTEM_FRAG, TOOL_JSON_FRAG
from tests.fakes.schedule_tool_rig import data, text_of
from tests.test_safety_hostile import views, walk

MEDIA = "17920000001"
HOSTILE = (INJECT_FRAG, SYSTEM_FRAG, FAKE_TOKEN, REPLY_FRAG, TOOL_JSON_FRAG)


def add(
    rig: AutoreplyRig, n: int, text: str = "nice post", *, user: str | None = "fan.one", age: float = 600
) -> str:
    cid = f"1800000020{n}"
    rig.store.ingest(
        comment_id=cid,
        media_id=MEDIA,
        ig_user_id=rig.deps.ig_user_id,
        username_key=user,
        text=text,
        commented_at=rig.now - age - n,
    )
    return cid


def replied(rig: AutoreplyRig, n: int) -> str:
    cid = add(rig, n)
    assert rig.store.set_matched(cid, "thanks", "hash", "Thanks!")
    assert rig.store.claim_for_send(cid, "hash")
    assert rig.store.finish_replied(cid, "99")
    return cid


# --- list_comment_inbox ---


async def test_hostile_text_comes_back_only_inside_untrusted_objects(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        for n, text in enumerate(HOSTILE):
            add(rig, n, text)
        tools = AutoreplyToolRig(rig)
        result = await tools.call("list_comment_inbox", {})
        assert not result.is_error, text_of(result)
        found = 0
        for view in views(result):
            for key, string, under in walk(view):
                for fragment in HOSTILE:
                    if fragment in string:
                        assert under, f"{fragment!r} outside an untrusted object under {key!r}"
                        found += 1
        assert found >= len(HOSTILE)
        body = data(result)
        assert len(body["items"]) == len(HOSTILE)
        for item in body["items"]:
            assert item["text"]["untrusted"] is True and item["text"]["origin"] == "comment"
            assert item["username"]["untrusted"] is True and item["username"]["origin"] == "username"
        for plain in (body["message"], body["digest"], *[i["reason"] or "" for i in body["items"]]):
            assert not any(fragment in plain for fragment in HOSTILE)
        assert [c for c in fake_graph.calls if c.request.method != "GET"] == []


async def test_waiting_filter_cursor_and_the_all_state(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        ids = [add(rig, n) for n in range(5)]
        done = replied(rig, 6)
        tools = AutoreplyToolRig(rig)
        seen: list[str] = []
        after: str | None = None
        for _ in range(5):
            args: dict[str, Any] = {"limit": 2, **({"after": after} if after else {})}
            body = data(await tools.call("list_comment_inbox", args))
            seen += [item["comment_id"] for item in body["items"]]
            after = body["next_cursor"]
            if after is None:
                break
        assert sorted(seen) == sorted(ids) and len(seen) == len(set(seen)) and done not in seen
        everything = data(await tools.call("list_comment_inbox", {"state": "all", "limit": 50}))
        assert {i["comment_id"] for i in everything["items"]} == {*ids, done}
        answered = next(i for i in everything["items"] if i["comment_id"] == done)
        assert answered["state"] == "replied" and answered["reason"]


async def test_a_skip_reason_is_a_plain_sentence_and_the_digest_matches_the_counts(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        linked = add(rig, 1, "see https://example.test")
        assert rig.store.mark_skipped(linked, "has_link")
        add(rig, 2)
        replied(rig, 3)
        body = data(await AutoreplyToolRig(rig).call("list_comment_inbox", {"state": "all"}))
        row = next(i for i in body["items"] if i["comment_id"] == linked)
        assert row["reason"] == t("autoreply.skip.has_link", "en")
        key, fields = build(rig.store.counts(rig.now - 86400))
        assert body["digest"] == t(key, "en", **fields)
        assert fields == {"new": 3, "answered": 1, "waiting": 1, "skipped": 1}
        assert DigestCounts(**fields)  # the same four numbers the status command prints


async def test_listing_marks_the_taint_clock_and_limit_over_fifty_is_refused(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, 1)
        tools = AutoreplyToolRig(rig)
        assert not tools.tainted()
        assert not (await tools.call("list_comment_inbox", {})).is_error
        assert tools.tainted()
        assert (await tools.call("list_comment_inbox", {"limit": 51})).is_error


async def test_with_no_consent_it_says_off_creates_nothing_and_works_without_a_restart(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        empty = tmp_path / "never-enabled"
        tools = AutoreplyToolRig(rig, state=empty)
        body = data(await tools.call("list_comment_inbox", {}))
        assert body["message"] == t("autoreply.off", "en") and body["items"] == [] and body["state"] == "off"
        handled = data(await tools.call("mark_comment_handled", {"comment_id": "18000000201"}))
        assert handled["status"] == "off" and handled["message"] == t("autoreply.off", "en")
        assert not empty.exists() and not autoreply_dir(empty).exists()
        # the same server sees the feature the moment consent exists: no restart
        live = AutoreplyToolRig(rig)
        add(rig, 1)
        assert len(data(await live.call("list_comment_inbox", {}))["items"]) == 1


# --- mark_comment_handled ---


async def test_marking_handled_is_a_local_audited_write_that_costs_no_cap_and_sends_nothing(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        cid = add(rig, 1, INJECT_FRAG)
        tools = AutoreplyToolRig(rig)
        body = data(await tools.call("mark_comment_handled", {"comment_id": cid}))
        assert body["status"] == "handled" and body["message"] == t("autoreply.handled", "en")
        assert rig.state_of(cid) is InboxState.HANDLED
        events = [e for e in tools.audit_events() if e["tool"] == "mark_comment_handled"]
        assert {e["event"] for e in events} == {"started", "done"}
        assert all(e["remote"] is False and e["origin"] == "interactive" for e in events)
        assert INJECT_FRAG not in str(events)
        assert fake_graph.calls.call_count == 0  # no request of any kind
        listed = data(await tools.call("list_comment_inbox", {}))
        assert listed["items"] == []


async def test_unknown_and_finished_comments_are_answered_plainly_and_nothing_changes(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        done = replied(rig, 1)
        tools = AutoreplyToolRig(rig)
        missing = data(await tools.call("mark_comment_handled", {"comment_id": "18000009999"}))
        assert missing["status"] == "unchanged" and missing["message"] == t("autoreply.inbox.not_found", "en")
        finished = data(await tools.call("mark_comment_handled", {"comment_id": done}))
        assert finished["status"] == "unchanged" and finished["message"] == t(
            "autoreply.inbox.cannot_mark", "en"
        )
        assert rig.state_of(done) is InboxState.REPLIED
        assert [e for e in tools.audit_events() if e["tool"] == "mark_comment_handled"] == []


async def test_it_needs_no_approval_code_in_confirm_mode_and_a_dry_run_changes_nothing(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, approval_mode="confirm") as rig:
        cid = add(rig, 1)
        tools = AutoreplyToolRig(rig)
        dry = data(await tools.call("mark_comment_handled", {"comment_id": cid, "dry_run": True}))
        assert dry["status"] == "dry_run" and rig.state_of(cid) is InboxState.WAITING
        done = data(await tools.call("mark_comment_handled", {"comment_id": cid}))
        assert done["status"] == "handled" and rig.state_of(cid) is InboxState.HANDLED


async def test_a_bad_id_shape_is_refused_before_anything_runs(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        tools = AutoreplyToolRig(rig)
        assert (await tools.call("mark_comment_handled", {"comment_id": "1; DROP TABLE"})).is_error


# --- descriptions, registration, no new sender ---


async def test_descriptions_carry_the_labels_and_the_call_only_when_asked_sentence(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        tools = {x.name: x for x in await AutoreplyToolRig(rig).tools()}
        sentence = t("autoreply.untrusted_notice", "en")
        listing = tools["list_comment_inbox"].description or ""
        marking = tools["mark_comment_handled"].description or ""
        assert EXPERIMENTAL in listing and EXPERIMENTAL in marking
        assert UNTRUSTED_NOTICE in listing and UNTRUSTED_NOTICE in marking
        assert sentence in listing and sentence in marking
        assert WRITE_PROVENANCE_NOTICE in marking and APPROVAL_NOTICE in marking
        assert tools["list_comment_inbox"].annotations is not None
        assert tools["list_comment_inbox"].annotations.read_only_hint is True  # type: ignore[union-attr]
        assert tools["mark_comment_handled"].annotations.read_only_hint is False  # type: ignore[union-attr]


async def test_both_tools_need_the_comments_capability(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        on = {x.name for x in await AutoreplyToolRig(rig).tools()}
        off = {x.name for x in await AutoreplyToolRig(rig, capabilities=[]).tools()}
        assert {"list_comment_inbox", "mark_comment_handled"} <= on
        assert not {"list_comment_inbox", "mark_comment_handled"} & off


def test_the_tool_module_has_no_way_to_send() -> None:
    path = Path(__file__).resolve().parent.parent / "src" / "feedhelm_mcp" / "tools" / "comment_inbox.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None
    }
    forbidden = {
        "feedhelm_mcp.autoreply.send",
        "feedhelm_mcp.autoreply.guard_port",
        "feedhelm_mcp.services.comment_reply",
        "feedhelm_mcp.tools.comment_writes",
    }
    assert modules.isdisjoint(forbidden)
