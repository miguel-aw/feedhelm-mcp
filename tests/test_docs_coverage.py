"""Docs are tied to code: every error rule (and later every limit) must be documented."""

from pathlib import Path

import pytest

from feedhelm_mcp.graph.errors import RULES, ErrorKind, Rule
from feedhelm_mcp.safety.limits import CAPABILITY_LIMITS, Limit
from feedhelm_mcp.safety.verified import VERIFIED_MATRIX, is_verified, row_for

ROOT = Path(__file__).resolve().parent.parent
TROUBLESHOOTING = ("docs/en/troubleshooting.md", "docs/pt-BR/troubleshooting.md")


def rule_label(rule: Rule) -> str:
    """How a rule is written in the docs: `200 / 5258005`, `* / 2207052` (any code), `190`, `200-299`."""
    code = rule.code
    if isinstance(code, range):
        text = f"{code.start}-{code.stop - 1}"
    elif code is None:
        text = "*"
    else:
        text = str(code)
    return text if rule.subcode is None else f"{text} / {rule.subcode}"


def test_label_code_and_subcode() -> None:
    assert rule_label(Rule(200, 5258005, ErrorKind.ACCOUNT_LOCKED, "k")) == "200 / 5258005"


def test_label_subcode_only() -> None:
    assert rule_label(Rule(None, 2207052, ErrorKind.MEDIA_FETCH, "k")) == "* / 2207052"


def test_label_code_only_and_range() -> None:
    assert rule_label(Rule(190, None, ErrorKind.TOKEN_INVALID, "k")) == "190"
    assert rule_label(Rule(range(200, 300), None, ErrorKind.PERMISSION, "k")) == "200-299"


def test_labels_are_unique() -> None:
    labels = [rule_label(r) for r in RULES]
    assert len(labels) == len(set(labels))


@pytest.mark.parametrize("rel", TROUBLESHOOTING)
@pytest.mark.parametrize("rule", RULES, ids=rule_label)
def test_errors_documented(rule: Rule, rel: str) -> None:
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert f"`{rule_label(rule)}`" in text, f"{rel}: no row for {rule_label(rule)}"


AFTER_PUBLISHING = ("docs/en/after-publishing.md", "docs/pt-BR/after-publishing.md")
UNDO_TOOLS = (
    "delete_media",
    "set_comments_enabled",
    "set_comment_hidden",
    "delete_comment",
    "cancel_scheduled",
    "reschedule_scheduled",
)


@pytest.mark.parametrize("rel", AFTER_PUBLISHING)
@pytest.mark.parametrize("limit", CAPABILITY_LIMITS, ids=lambda lim: lim.key)
def test_limits_documented(limit: Limit, rel: str) -> None:
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert text.count(f"<!-- limit:{limit.key} -->") == 1, f"{rel}: marker for {limit.key}"


def _known_tool_names() -> set[str]:
    import asyncio

    from tests.fakes.engage_tool_rig import EngageToolRig

    rig = EngageToolRig("CANARY-docs", write_capabilities=["publish", "comments", "messages", "delete"])
    return {t.name for t in asyncio.run(rig.tools())} | {row.tool for row in VERIFIED_MATRIX}


def test_undo_tools_exist() -> None:
    assert set(UNDO_TOOLS) <= _known_tool_names()


@pytest.mark.parametrize("rel", AFTER_PUBLISHING)
@pytest.mark.parametrize("tool", UNDO_TOOLS)
def test_undo_tools_documented(tool: str, rel: str) -> None:
    lines = [ln for ln in (ROOT / rel).read_text(encoding="utf-8").splitlines() if f"`{tool}`" in ln]
    assert lines, f"{rel}: {tool} not mentioned"
    if not is_verified(row_for(tool)):
        assert any("[EXPERIMENTAL]" in ln for ln in lines), f"{rel}: {tool} lacks [EXPERIMENTAL]"
