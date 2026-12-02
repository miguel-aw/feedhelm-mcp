"""ENG-06: the VERIFIED matrix is complete, honest, and tied to every tool's [EXPERIMENTAL] label."""

import asyncio
import dataclasses
import re
from pathlib import Path

import pytest

from feedhelm_mcp.i18n.catalog import KEY_PATTERN, MESSAGES
from feedhelm_mcp.safety.verified import (
    GRANDFATHERED_TOOLS,
    VERIFIED_MATRIX,
    Verified,
    is_verified,
    row_for,
)

ALL_CAPABILITIES = ["publish", "delete", "comments", "messages", "collaboration"]
# Pinned here as well: a new tool can never be added to the grandfathered set unnoticed.
UNLABELLED_BEFORE_MATRIX = frozenset(
    {
        "server_status",
        "verify_account",
        "get_publishing_quota",
        "list_media",
        "get_media",
        "get_container_status",
        "list_audit_log",
        "get_write_limits",
        "publish_image",
        "publish_carousel",
        "continue_publish",
    }
)
# Grandfathered tools that later got a dated live "works" row (06-15 live gate, 2026-11-21).
LIVE_VERIFIED = frozenset({"publish_image", "verify_account", "list_media", "publish_carousel"})
# Phase 7 tools with a dated live row (partial gate 07-10; one date each, 2026-11-22/23).
PHASE7_LIVE = {
    "list_comments": "2026-11-22",
    "list_comment_replies": "2026-11-23",
    "reply_to_comment": "2026-11-23",
    "set_comment_hidden": "2026-11-24",
    "delete_comment": "2026-11-26",
}
# Phase 8 scheduling tools with a dated live row (partial gate 08-15, 2026-11-24).
PHASE8_LIVE = {
    "schedule_post": "2026-11-24",
    "list_scheduled": "2026-11-24",
    "cancel_scheduled": "2026-11-25",
    "reschedule_scheduled": "2026-11-25",
}
# File-publish tools verified live: 2026-11-30, and the Story on 2026-12-02 (dry run, then one real call).
FILE_PUBLISH_LIVE = {
    "publish_image_file": "2026-11-30",
    "publish_reel_file": "2026-11-30",
    "publish_carousel_file": "2026-11-30",
    "publish_story_file": "2026-12-02",
}
# list_stories: worked once on Facebook Login (2026-12-02), quick 261202-fx2.
STORIES_LIVE = {"list_stories": "2026-12-02"}
PHASE7_TOOLS = frozenset(
    {
        "list_comments",
        "list_comment_replies",
        "reply_to_comment",
        "set_comment_hidden",
        "delete_comment",
        "list_conversations",
        "read_conversation",
        "send_dm_reply",
    }
)


def listed_tools() -> dict[str, bool]:
    """Every tool the server can list with all four capabilities on: name -> carries [EXPERIMENTAL]."""
    from tests.fakes.engage_tool_rig import EngageToolRig
    from tests.fakes.object_store import FakeObjectStore
    from tests.fakes.publish_file_rig import HeadRecorder, make_ports
    from tests.fakes.publish_tool_rig import PublishToolRig

    ports = make_ports(FakeObjectStore(), Path.home(), HeadRecorder())
    publish = PublishToolRig("CANARY-matrix", ports, with_undo=True, write_capabilities=ALL_CAPABILITIES)
    engage = EngageToolRig("CANARY-matrix", write_capabilities=ALL_CAPABILITIES)
    from tests.fakes.schedule_tool_rig import ScheduleToolRig

    schedule = ScheduleToolRig("CANARY-matrix", ports, write_capabilities=ALL_CAPABILITIES)
    tools = [*asyncio.run(publish.tools()), *asyncio.run(engage.tools()), *asyncio.run(schedule.tools())]
    return {tool.name: "[EXPERIMENTAL]" in (tool.title or "") for tool in tools}


def tie_problems(flags: dict[str, bool]) -> list[str]:
    """The ENG-06 rule: experimental exactly when not verified and not grandfathered."""
    problems = []
    for name, experimental in sorted(flags.items()):
        row = next((r for r in VERIFIED_MATRIX if r.tool == name), None)
        if row is None:
            problems.append(f"{name}: no matrix row")
            continue
        expected = not (is_verified(row) or name in GRANDFATHERED_TOOLS)
        if experimental != expected:
            problems.append(f"{name}: experimental={experimental} but the matrix says {expected}")
    problems.extend(f"{r.tool}: stale row" for r in VERIFIED_MATRIX if r.tool not in flags)
    return problems


def test_every_listed_tool_has_exactly_one_row_and_no_row_is_stale() -> None:
    flags = listed_tools()
    assert len(flags) == 43
    tools = [row.tool for row in VERIFIED_MATRIX]
    assert len(tools) == len(set(tools)) and tools == sorted(tools)
    assert set(tools) == set(flags)


def test_the_label_is_tied_to_the_row_for_every_tool() -> None:
    assert tie_problems(listed_tools()) == []


def test_a_planted_unlabelled_unverified_tool_is_reported() -> None:
    flags = listed_tools()
    flags["send_dm_reply"] = False  # label removed without a "works" row
    flags["set_comments_enabled"] = False
    problems = tie_problems(flags)
    assert any(p.startswith("send_dm_reply") for p in problems)
    assert any(p.startswith("set_comments_enabled") for p in problems)
    flags = listed_tools()
    flags["brand_new_tool"] = False  # cannot join the grandfathered set
    assert tie_problems(flags) == ["brand_new_tool: no matrix row"]


def test_a_verified_row_requires_the_label_to_be_gone() -> None:
    planted = dataclasses.replace(
        row_for("send_dm_reply"),
        live_tested=True,
        date="2026-12-01",
        login_path="facebook_login",
        outcome="works",
    )
    assert is_verified(planted)
    assert not is_verified(dataclasses.replace(planted, outcome="meta_error"))
    assert not is_verified(dataclasses.replace(planted, live_tested=False))
    assert not is_verified(dataclasses.replace(planted, date="1 Dec"))
    assert not is_verified(dataclasses.replace(planted, date=None))
    assert not is_verified(dataclasses.replace(planted, login_path=None))


def test_grandfathered_set_is_frozen_and_honest() -> None:
    assert GRANDFATHERED_TOOLS == UNLABELLED_BEFORE_MATRIX
    for name in GRANDFATHERED_TOOLS - LIVE_VERIFIED:
        row = row_for(name)
        assert row.outcome == "unlabelled_before_matrix" and row.live_tested is False and row.date is None
        assert row.note_key == "verified.note_before_matrix"
    assert (
        not {r.tool for r in VERIFIED_MATRIX if r.outcome == "unlabelled_before_matrix"} - GRANDFATHERED_TOOLS
    )


def test_only_the_live_tried_tools_are_verified_so_far() -> None:
    assert {r.tool for r in VERIFIED_MATRIX if is_verified(r)} == LIVE_VERIFIED | set(PHASE7_LIVE) | set(
        PHASE8_LIVE
    ) | set(FILE_PUBLISH_LIVE) | set(STORIES_LIVE)
    assert row_for("publish_carousel").date == "2026-11-26" and row_for("list_media").date == "2026-11-21"
    for name, date in {**PHASE7_LIVE, **PHASE8_LIVE, **FILE_PUBLISH_LIVE, **STORIES_LIVE}.items():
        assert (row_for(name).date, row_for(name).login_path) == (date, "facebook_login")
    for name in LIVE_VERIFIED:
        row = row_for(name)
        day = "2026-11-26" if name == "publish_carousel" else "2026-11-21"
        assert (row.date, row.login_path, row.outcome) == (day, "facebook_login", "works")
    assert row_for("get_media").live_tested is False  # never called live


def test_phase7_tools_without_a_live_row_are_not_tested() -> None:
    for name in PHASE7_TOOLS - set(PHASE7_LIVE):
        row = row_for(name)
        assert (row.live_tested, row.outcome, row.date, row.login_path) == (False, "not_tested", None, None)
        assert row.note_key == "verified.note_not_tested"


def test_rows_are_internally_consistent() -> None:
    for row in VERIFIED_MATRIX:
        if not row.live_tested:
            assert row.date is None and row.login_path is None, row.tool
        if row.outcome == "not_tested":
            assert row.live_tested is False, row.tool
        if row.live_tested:
            assert row.date is not None and re.fullmatch(r"\d{4}-\d{2}-\d{2}", row.date), row.tool
        assert isinstance(row, Verified)


def test_row_text_holds_no_identifier_handle_link_or_path() -> None:
    home = str(Path.home())
    for row in VERIFIED_MATRIX:
        text = " ".join(str(v) for v in dataclasses.astuple(row) if v is not None)
        assert not re.search(r"\d{7,}", text), row.tool
        assert "@" not in text and "http" not in text and "/Users/" not in text and home not in text, row.tool


def test_notes_exist_in_both_languages_and_the_prefix_is_accepted() -> None:
    for key in (
        "verified.note_before_matrix",
        "verified.note_app_role_only",
        "verified.note_not_tested",
        "verified.note_live_publish_image",
        "verified.note_live_publish_image_file",
        "verified.note_live_publish_reel_file",
        "verified.note_live_publish_carousel_file",
        "verified.note_live_verify_account",
        "verified.note_live_list_media",
        "verified.note_live_list_comments",
        "verified.note_live_list_comment_replies",
        "verified.note_live_reply_to_comment",
    ):
        assert KEY_PATTERN.match(key)
        assert (
            MESSAGES[key]["en"] and MESSAGES[key]["pt-BR"] and MESSAGES[key]["en"] != MESSAGES[key]["pt-BR"]
        )
    for row in VERIFIED_MATRIX:
        if row.note_key is not None:
            assert row.note_key in MESSAGES, row.tool


def test_row_for_unknown_tool_raises() -> None:
    with pytest.raises(KeyError):
        row_for("nope")


# ---- docs/VERIFIED.md and the get_write_limits view ----

DOC = Path(__file__).resolve().parent.parent / "docs" / "VERIFIED.md"
HEADERS = {
    "en": "| Tool | Live tested | Date | Login path | Outcome | Note |",
    "pt-BR": "| Ferramenta | Testado ao vivo | Data | Tipo de login | Resultado | Observação |",
}
SECTIONS = {"en": "## English", "pt-BR": "## Português (Brasil)"}


def _word(key: str, lang: str) -> str:
    return MESSAGES[key][lang]  # type: ignore[index]


def render_rows(lang: str) -> list[str]:
    """The table rows the doc must hold, rendered from the data."""
    rows = []
    for row in VERIFIED_MATRIX:
        cells = [
            f"`{row.tool}`",
            _word("verified.yes" if row.live_tested else "verified.no", lang),
            row.date or "-",
            _word(f"verified.login.{row.login_path}", lang) if row.login_path else "-",
            _word(f"verified.outcome.{row.outcome}", lang),
            _word(row.note_key, lang) if row.note_key else "-",
        ]
        rows.append("| " + " | ".join(cells) + " |")
    return rows


def _section(text: str, lang: str) -> str:
    start = text.index(SECTIONS[lang])
    others = [text.find(marker, start + 1) for marker in SECTIONS.values()]
    ends = [i for i in others if i != -1]
    return text[start : min(ends) if ends else len(text)]


def test_the_doc_tables_equal_the_data_in_both_languages() -> None:
    text = DOC.read_text(encoding="utf-8")
    for lang in ("en", "pt-BR"):
        section = _section(text, lang)
        lines = section.splitlines()
        assert HEADERS[lang] in lines, lang
        table = [line for line in lines if line.startswith("| `")]
        assert table == render_rows(lang), lang


def test_the_doc_explains_the_rules_in_both_languages() -> None:
    text = DOC.read_text(encoding="utf-8")
    en, pt = _section(text, "en"), _section(text, "pt-BR")
    for phrase in ("live tested", "placeholders", "[EXPERIMENTAL]", "login path"):
        assert phrase in en, phrase
    for phrase in ("testado ao vivo", "marcadores", "[EXPERIMENTAL]", "tipo de login"):
        assert phrase in pt, phrase


def test_the_doc_holds_no_identifier_link_or_path() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert not re.search(r"\d{7,}", text)
    assert "@" not in text and "http" not in text and "/Users/" not in text


def test_words_exist_in_both_languages() -> None:
    keys = ["verified.yes", "verified.no"]
    keys += [f"verified.login.{x}" for x in ("facebook_login", "instagram_login", "unified_login")]
    keys += [
        f"verified.outcome.{x}"
        for x in ("works", "refused_locally", "meta_error", "not_tested", "unlabelled_before_matrix")
    ]
    for key in keys:
        assert MESSAGES[key]["en"] and MESSAGES[key]["pt-BR"], key


# ---- the autoreply feature table (Phase 10): EXPERIMENTAL and never tried live ----

FEATURE_IDS = ["autoreply_tier1", "autoreply_tier2", "autoreply_tier3"]
FEATURE_HEADERS = {
    "en": "| Feature | Live tested | Date | Login path | Outcome | Note |",
    "pt-BR": "| Recurso | Testado ao vivo | Data | Tipo de login | Resultado | Observação |",
}


def render_feature_rows(lang: str) -> list[str]:
    from feedhelm_mcp.safety.verified import AUTOREPLY_FEATURES

    rows = []
    for row in AUTOREPLY_FEATURES:
        cells = [
            _word(f"verified.feature.{row.tool}", lang),
            _word("verified.yes" if row.live_tested else "verified.no", lang),
            row.date or "-",
            _word(f"verified.login.{row.login_path}", lang) if row.login_path else "-",
            _word(f"verified.outcome.{row.outcome}", lang),
            _word(row.note_key, lang) if row.note_key else "-",
        ]
        rows.append("| " + " | ".join(cells) + " |")
    return rows


def test_only_autoreply_level_1_was_tried_live_and_the_others_stay_experimental() -> None:
    from feedhelm_mcp.safety.verified import AUTOREPLY_FEATURES

    assert [row.tool for row in AUTOREPLY_FEATURES] == FEATURE_IDS
    for row in AUTOREPLY_FEATURES:
        assert row.note_key == f"verified.note_{row.tool}"
        for lang in ("en", "pt-BR"):
            assert _word(f"verified.feature.{row.tool}", lang)
    tier1, tier2, tier3 = AUTOREPLY_FEATURES
    assert (tier1.live_tested, tier1.outcome, tier1.date, tier1.login_path) == (
        True,
        "works",
        "2026-11-27",
        "facebook_login",
    )
    assert is_verified(tier1)
    for row in (tier2, tier3):
        assert (row.live_tested, row.outcome, row.date, row.login_path) == (False, "not_tested", None, None)
        for lang in ("en", "pt-BR"):
            assert "EXPERIMENTAL" in _word(row.note_key, lang), (row.tool, lang)
        assert not is_verified(row)
    assert {r.tool for r in AUTOREPLY_FEATURES}.isdisjoint({r.tool for r in VERIFIED_MATRIX})


def test_the_doc_feature_table_equals_the_data_in_both_languages() -> None:
    text = DOC.read_text(encoding="utf-8")
    for lang in ("en", "pt-BR"):
        lines = _section(text, lang).splitlines()
        assert FEATURE_HEADERS[lang] in lines, lang
        table = [
            ln
            for ln in lines
            if ln.startswith("| ")
            and not ln.startswith(("| `", "| Tool", "| Ferramenta", "| Feature", "| Recurso"))
        ]
        assert table == render_feature_rows(lang), lang


def test_the_scheduling_rows_hold_only_the_observed_live_results() -> None:
    for name, date in (
        ("schedule_post", "2026-11-24"),
        ("list_scheduled", "2026-11-24"),
        ("cancel_scheduled", "2026-11-25"),
        ("reschedule_scheduled", "2026-11-25"),
    ):
        row = row_for(name)
        assert (row.live_tested, row.outcome, row.date, row.login_path) == (
            True,
            "works",
            date,
            "facebook_login",
        ), name
    assert row_for("schedule_reel").outcome == "not_tested"


def test_the_comment_rows_hold_only_the_observed_live_results() -> None:
    expected = {
        "list_comments": ("2026-11-22", "verified.note_live_list_comments"),
        "list_comment_replies": ("2026-11-23", "verified.note_live_list_comment_replies"),
        "reply_to_comment": ("2026-11-23", "verified.note_live_reply_to_comment"),
        "set_comment_hidden": ("2026-11-24", "verified.note_live_set_comment_hidden"),
    }
    for name, (date, note) in expected.items():
        row = row_for(name)
        assert (row.live_tested, row.outcome, row.date, row.login_path, row.note_key) == (
            True,
            "works",
            date,
            "facebook_login",
            note,
        )
    for name in ("send_dm_reply", "set_comments_enabled"):
        assert row_for(name).outcome == "not_tested", name
