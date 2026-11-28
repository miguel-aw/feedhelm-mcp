"""Honest Meta after-publish limits: data for Phase 6 and the always-registered read tool."""

import dataclasses

import pytest
import respx

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.i18n.catalog import MESSAGES, t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.limits import CAPABILITY_LIMITS, Limit
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.clock import FakeClock
from tests.mcp_harness import call_tool, list_tools

EXPECTED = {
    "caption_edit": "no",
    "media_replace": "no",
    "carousel_child_delete": "no",
    "media_delete": "unverified",
    "comment_edit": "no",
    "comment_reply_hide_delete_toggle": "yes",
    "publish_caption_silently_dropped": "yes",
    # Phase 6 (06-12)
    "carousel_child_edit": "no",
    "correction_is_delete_and_republish": "yes",
    "media_delete_facebook_login": "unverified",
    "media_delete_instagram_login": "no",
    "comment_toggle": "unverified",
    "resumable_upload": "unverified",
    "carousel_max_items": "yes",
    "ai_label_read_back": "yes",
    # Phase 7 (07-07)
    "comment_reply_hidden": "no",
    "comment_live_video": "no",
    "comment_hide_owner_comment": "no",
    "comment_moderation_live": "unverified",
    "dm_window_standard": "yes",
    "dm_human_agent": "no",
    "dm_ctd_ad": "no",
    "private_reply": "no",
    "dm_last_20_messages": "yes",
    "dm_text_only": "yes",
    "dm_moves_to_general": "yes",
    "dm_requests_30_days": "yes",
    "dm_standard_access_role_only": "unverified",
    "dm_unified_login_node": "unverified",
    "dm_send_live": "unverified",
}
PHASE7 = {
    "comment_reply_hidden": ("comments", "high"),
    "comment_live_video": ("comments", "high"),
    "comment_hide_owner_comment": ("comments", "high"),
    "comment_moderation_live": ("comments", "medium"),
    "dm_window_standard": ("messages", "high"),
    "dm_human_agent": ("messages", "high"),
    "dm_ctd_ad": ("messages", "medium"),
    "private_reply": ("messages", "high"),
    "dm_last_20_messages": ("messages", "high"),
    "dm_text_only": ("messages", "high"),
    "dm_moves_to_general": ("messages", "medium"),
    "dm_requests_30_days": ("messages", "medium"),
    "dm_standard_access_role_only": ("messages", "medium"),
    "dm_unified_login_node": ("messages", "medium"),
    "dm_send_live": ("messages", "medium"),
}
OLD_SEVEN = (
    "caption_edit",
    "media_replace",
    "carousel_child_delete",
    "media_delete",
    "comment_edit",
    "comment_reply_hide_delete_toggle",
    "publish_caption_silently_dropped",
)
NEW_CAPABILITIES = {
    "carousel_child_edit": ("publish", "high"),
    "correction_is_delete_and_republish": ("publish", "high"),
    "media_delete_facebook_login": ("delete", "medium"),
    "media_delete_instagram_login": ("delete", "medium"),
    "comment_toggle": ("comments", "medium"),
    "resumable_upload": ("publish", "medium"),
    "carousel_max_items": ("publish", "high"),
    "ai_label_read_back": ("publish", "high"),
}


def test_limits_have_the_agreed_keys_and_flags() -> None:
    assert {limit.key: limit.supported for limit in CAPABILITY_LIMITS} == EXPECTED
    assert len({limit.key for limit in CAPABILITY_LIMITS}) == len(CAPABILITY_LIMITS)
    by_key = {limit.key: limit for limit in CAPABILITY_LIMITS}
    assert by_key["media_delete"].confidence == "medium"
    with pytest.raises(dataclasses.FrozenInstanceError):
        by_key["media_delete"].supported = "yes"  # type: ignore[misc]
    assert isinstance(CAPABILITY_LIMITS, tuple) and all(isinstance(x, Limit) for x in CAPABILITY_LIMITS)


def test_every_note_exists_in_both_languages() -> None:
    for limit in CAPABILITY_LIMITS:
        assert limit.note_key in MESSAGES, limit.key
        for lang in ("en", "pt-BR"):
            assert t(limit.note_key, lang) != limit.note_key  # type: ignore[arg-type]
        assert t(limit.note_key, "en") != t(limit.note_key, "pt-BR")


def test_the_notes_say_what_matters() -> None:
    en = {limit.key: t(limit.note_key, "en").lower() for limit in CAPABILITY_LIMITS}
    assert (
        "delete" in en["caption_edit"] and "republish" in en["caption_edit"] and "lost" in en["caption_edit"]
    )
    assert "republish" in en["media_replace"] and "lost" in en["media_replace"]
    assert "whole carousel" in en["carousel_child_delete"]
    assert "login" in en["media_delete"] and "live" in en["media_delete"]
    assert en["media_delete"].startswith("unverified")
    assert "read" in en["publish_caption_silently_dropped"]


def _server(rt: ReadRuntime, redactor: Redactor) -> object:
    return build_server(
        build_read_specs(rt, load_settings(), "0.1.0"),
        redactor,
        version="0.1.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


async def test_tool_is_registered_with_writes_off_and_makes_no_graph_call(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    server = _server(read_runtime, graph_redactor)
    tool = next(x for x in await list_tools(server) if x.name == "get_write_limits")
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is True and tool.annotations.idempotent_hint is True
    assert tool.annotations.open_world_hint is False
    result = await call_tool(server, "get_write_limits")
    assert not result.is_error and result.structured_content is not None
    limits = {x["key"]: x for x in result.structured_content["limits"]}
    assert set(limits) == set(EXPECTED)
    assert limits["media_delete"]["supported"] == "unverified"
    assert limits["caption_edit"]["note"] == t("limits.caption_edit", "en")
    assert fake_graph.calls.call_count == 0


async def test_tool_answers_in_portuguese(graph_redactor: Redactor, fake_clock: FakeClock) -> None:
    from pydantic import SecretStr

    rt = ReadRuntime(
        load_settings().settings,
        SecretStr("x" * 20),
        graph_redactor,
        "pt-BR",
        token_source="env",
        clock=fake_clock.now,
        sleep=fake_clock.sleep,
    )
    result = await call_tool(_server(rt, graph_redactor), "get_write_limits")
    assert result.structured_content is not None
    notes = {x["key"]: x["note"] for x in result.structured_content["limits"]}
    assert notes["caption_edit"] == t("limits.caption_edit", "pt-BR")


def test_the_original_seven_keep_their_keys_and_the_new_ones_have_the_agreed_flags() -> None:
    by_key = {limit.key: limit for limit in CAPABILITY_LIMITS}
    assert [limit.key for limit in CAPABILITY_LIMITS][:7] == list(OLD_SEVEN)
    assert len(CAPABILITY_LIMITS) == 30
    for key, (capability, confidence) in NEW_CAPABILITIES.items():
        assert by_key[key].capability == capability and by_key[key].confidence == confidence, key


def test_every_unverified_note_says_so_in_the_main_sentence_in_both_languages() -> None:
    unverified = [limit for limit in CAPABILITY_LIMITS if limit.supported == "unverified"]
    assert {limit.key for limit in unverified} == {
        "media_delete",
        "media_delete_facebook_login",
        "comment_toggle",
        "resumable_upload",
        "comment_moderation_live",
        "dm_standard_access_role_only",
        "dm_unified_login_node",
        "dm_send_live",
    }
    for limit in unverified:
        assert t(limit.note_key, "en").startswith("UNVERIFIED"), limit.key
        assert t(limit.note_key, "pt-BR").startswith("NÃO VERIFICADO"), limit.key


def test_the_new_notes_say_what_matters() -> None:
    en = {limit.key: t(limit.note_key, "en").lower() for limit in CAPABILITY_LIMITS}
    assert "carousel" in en["carousel_child_edit"] and "whole" in en["carousel_child_edit"]
    note = en["correction_is_delete_and_republish"]
    assert "delete" in note and "republish" in note and "likes" in note and "comments" in note
    assert (
        "facebook" in en["media_delete_facebook_login"]
        and "instagram_manage_contents" in en["media_delete_facebook_login"]
    )
    assert "instagram app" in en["media_delete_instagram_login"]
    assert "live" in en["comment_toggle"]
    assert "off by default" in en["resumable_upload"] and "facebook" in en["resumable_upload"]
    assert "10" in en["carousel_max_items"] and "may" in en["carousel_max_items"]
    assert "read" in en["ai_label_read_back"]


def test_the_old_comment_notes_do_not_promise_the_unverified_toggle() -> None:
    for key in ("comment_edit", "comment_reply_hide_delete_toggle"):
        text = next(t(x.note_key, "en") for x in CAPABILITY_LIMITS if x.key == key).lower()
        assert "turned on or off" not in text and "on or off" not in text


def test_there_is_exactly_one_limits_table() -> None:
    import pathlib

    src = pathlib.Path(__file__).resolve().parent.parent / "src"
    hits = [p for p in src.rglob("*.py") if "CAPABILITY_LIMITS: " in p.read_text(encoding="utf-8")]
    assert [p.name for p in hits] == ["limits.py"]


async def test_the_tool_reports_the_login_path_and_matching_summary(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    result = await call_tool(_server(read_runtime, graph_redactor), "get_write_limits")
    content = result.structured_content
    assert content is not None
    assert content["login_path"] == "facebook_login"
    assert len(content["limits"]) == 30 and content["summary"] == t("limits.summary", "en", count=30)
    assert fake_graph.calls.call_count == 0


async def test_the_tool_reports_instagram_login_for_that_host(
    graph_redactor: Redactor, fake_clock: FakeClock
) -> None:
    from pydantic import SecretStr

    rt = ReadRuntime(
        load_settings(overrides={"graph_host": "graph.instagram.com"}).settings,
        SecretStr("x" * 20),
        graph_redactor,
        "en",
        token_source="env",
        clock=fake_clock.now,
        sleep=fake_clock.sleep,
    )
    result = await call_tool(_server(rt, graph_redactor), "get_write_limits")
    assert result.structured_content is not None
    assert result.structured_content["login_path"] == "instagram_login"


def test_phase7_rows_have_the_agreed_capability_and_confidence() -> None:
    by_key = {limit.key: limit for limit in CAPABILITY_LIMITS}
    for key, (capability, confidence) in PHASE7.items():
        assert (by_key[key].capability, by_key[key].confidence) == (capability, confidence), key
        assert by_key[key].note_key == f"limits.{key}", key
    assert by_key["comment_edit"].supported == "no" and by_key["comment_edit"].confidence == "high"


def test_window_table_and_limits_cannot_disagree() -> None:
    from feedhelm_mcp.engage.window import WINDOW_RULES

    for rule in WINDOW_RULES.values():
        rows = [limit for limit in CAPABILITY_LIMITS if limit.note_key == rule.note_key]
        assert len(rows) == 1, rule.key
        assert rows[0].supported == ("yes" if rule.offered else "no"), rule.key
        assert rows[0].capability == "messages"


def test_the_phase7_notes_say_what_matters() -> None:
    en = {limit.key: t(limit.note_key, "en").lower() for limit in CAPABILITY_LIMITS}
    assert "hidden" in en["comment_reply_hidden"]
    assert "live" in en["comment_live_video"]
    assert "own" in en["comment_hide_owner_comment"] and "visible" in en["comment_hide_owner_comment"]
    assert "delete" in en["comment_edit"] and "new" in en["comment_edit"]
    assert "20" in en["dm_last_20_messages"]
    assert "text" in en["dm_text_only"]
    assert "general" in en["dm_moves_to_general"]
    assert "30" in en["dm_requests_30_days"]
    assert (
        "role" in en["dm_standard_access_role_only"]
        and "advanced access" in en["dm_standard_access_role_only"]
    )
    assert "page token" in en["dm_unified_login_node"]
    assert "live" in en["dm_send_live"] and "live" in en["comment_moderation_live"]
    for key in en:
        if key.startswith(("dm_", "comment_")) or key == "private_reply":
            assert "psid" not in en[key] and "igsid" not in en[key], key


async def test_phase7_rows_are_reported_in_portuguese(
    graph_redactor: Redactor, fake_clock: FakeClock
) -> None:
    from pydantic import SecretStr

    rt = ReadRuntime(
        load_settings().settings,
        SecretStr("x" * 20),
        graph_redactor,
        "pt-BR",
        token_source="env",
        clock=fake_clock.now,
        sleep=fake_clock.sleep,
    )
    result = await call_tool(_server(rt, graph_redactor), "get_write_limits")
    assert result.structured_content is not None
    notes = {x["key"]: x["note"] for x in result.structured_content["limits"]}
    for key in PHASE7:
        assert notes[key] == t(f"limits.{key}", "pt-BR"), key


async def test_the_tool_also_shows_the_verified_matrix(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    from feedhelm_mcp.safety.verified import VERIFIED_MATRIX

    result = await call_tool(_server(read_runtime, graph_redactor), "get_write_limits")
    content = result.structured_content
    assert content is not None and len(content["limits"]) == 30
    shown = {x["tool"]: x for x in content["verified"]}
    assert set(shown) == {row.tool for row in VERIFIED_MATRIX} and len(content["verified"]) == len(
        VERIFIED_MATRIX
    )
    reply = shown["send_dm_reply"]
    assert (reply["live_tested"], reply["date"], reply["login_path"], reply["outcome"]) == (
        False,
        None,
        None,
        "not_tested",
    )
    assert reply["note"] == t("verified.note_not_tested", "en")
    assert shown["get_media"]["outcome"] == "unlabelled_before_matrix"
    assert fake_graph.calls.call_count == 0
