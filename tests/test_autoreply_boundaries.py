"""Layering: core autoreply carries catalog keys only and reaches no network, process or model."""

import ast
from pathlib import Path

import pytest

from feedhelm_mcp.autoreply.model import RuleProblem, SkipReason, WaitReason
from feedhelm_mcp.i18n.catalog import MESSAGES

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "feedhelm_mcp" / "autoreply"

FORBIDDEN_ROOTS = frozenset({"socket", "ssl", "http", "urllib", "httpx", "subprocess", "anthropic", "openai"})
SHELL = ("feedhelm_mcp.i18n", "feedhelm_mcp.cli")
AI = "feedhelm_mcp.autoreply.ai"


def imported_modules(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append(node.module)
            if node.module == "feedhelm_mcp":
                found += [f"feedhelm_mcp.{a.name}" for a in node.names]
            if node.module == "feedhelm_mcp.autoreply":
                found += [f"feedhelm_mcp.autoreply.{a.name}" for a in node.names]
    return found


def violations(source: str, *, core: bool) -> list[str]:
    bad = []
    for mod in imported_modules(source):
        if mod.startswith(SHELL):
            bad.append(mod)
        if core and (mod.split(".")[0] in FORBIDDEN_ROOTS or mod == AI or mod.startswith(AI + ".")):
            bad.append(mod)
    return bad


def core_files() -> list[Path]:
    return [p for p in PKG.rglob("*.py") if "ai" not in p.relative_to(PKG).parts[:1]]


def test_package_exists_and_has_files() -> None:
    assert (PKG / "model.py").is_file()
    assert core_files()


def test_core_files_import_no_network_process_model_or_shell() -> None:
    offenders = {
        p.relative_to(ROOT).as_posix(): v
        for p in core_files()
        if (v := violations(p.read_text(encoding="utf-8"), core=True))
    }
    assert offenders == {}


def test_ai_files_still_never_import_shell() -> None:
    ai_dir = PKG / "ai"
    offenders = {
        p.relative_to(ROOT).as_posix(): v
        for p in (ai_dir.rglob("*.py") if ai_dir.exists() else [])
        if (v := violations(p.read_text(encoding="utf-8"), core=False))
    }
    assert offenders == {}


def test_detector_catches_planted_offenders() -> None:
    assert violations("import subprocess", core=True) == ["subprocess"]
    assert violations("from urllib.request import urlopen", core=True) == ["urllib.request"]
    assert violations("import httpx", core=True) == ["httpx"]
    assert violations("from feedhelm_mcp.i18n.catalog import t", core=True) == ["feedhelm_mcp.i18n.catalog"]
    assert violations("from feedhelm_mcp import cli", core=True) == ["feedhelm_mcp.cli"]
    assert violations("from feedhelm_mcp.autoreply.ai import x", core=True) == [AI]
    assert violations("import subprocess", core=False) == []
    assert violations("from feedhelm_mcp.cli.output import x", core=False) == ["feedhelm_mcp.cli.output"]


@pytest.mark.parametrize(
    ("prefix", "enum"),
    [("autoreply.skip.", SkipReason), ("autoreply.wait.", WaitReason), ("autoreply.rule.", RuleProblem)],
)
def test_every_enum_value_has_a_catalog_message_in_both_languages(prefix: str, enum: type) -> None:
    for member in enum:
        entry = MESSAGES.get(prefix + member.value)
        assert entry is not None, prefix + member.value
        assert entry["en"].strip() and entry["pt-BR"].strip(), prefix + member.value
        assert entry["en"] != entry["pt-BR"], prefix + member.value


EXTRA_KEYS = (
    "autoreply.digest",
    "autoreply.off",
    "autoreply.handled",
    "autoreply.untrusted_notice",
    "autoreply.unknown_check_instagram",
    "autoreply.uninstall_note",
    "verified.note_list_comment_inbox",
    "verified.note_mark_comment_handled",
    "verified.note_autoreply_tier1",
    "verified.note_autoreply_tier2",
    "verified.note_autoreply_tier3",
)


@pytest.mark.parametrize("key", EXTRA_KEYS)
def test_extra_autoreply_messages_exist_in_both_languages(key: str) -> None:
    entry = MESSAGES[key]
    assert entry["en"].strip() and entry["pt-BR"].strip()
    assert entry["en"] != entry["pt-BR"]
    if key.startswith("verified.note_") and not key.endswith("_tier1"):  # level 1 was tried live
        assert "experimental" in entry["en"].lower() or "EXPERIMENTAL" in entry["en"]


def test_digest_message_has_the_four_fields_in_both_languages() -> None:
    for lang in ("en", "pt-BR"):
        text = MESSAGES["autoreply.digest"][lang]  # type: ignore[index]
        for field in ("{new}", "{answered}", "{waiting}", "{skipped}"):
            assert field in text


READ_ONLY_FILES = ("poll.py", "triage.py")
WRITER_MODULES = (
    "feedhelm_mcp.autoreply.send",
    "feedhelm_mcp.autoreply.guard_port",
    "feedhelm_mcp.services.comment_reply",
    "feedhelm_mcp.safety.facade",
    "feedhelm_mcp.safety.guard",
    "feedhelm_mcp.safety.wiring",
)


def writer_imports(source: str) -> list[str]:
    return [m for m in imported_modules(source) if m in WRITER_MODULES]


@pytest.mark.parametrize("name", READ_ONLY_FILES)
def test_the_collector_files_import_no_writer(name: str) -> None:
    path = PKG / name
    if path.exists():
        assert writer_imports(path.read_text(encoding="utf-8")) == []


def test_writer_detector_catches_planted_offenders() -> None:
    assert writer_imports("from feedhelm_mcp.autoreply.send import send_one") == [
        "feedhelm_mcp.autoreply.send"
    ]
    assert writer_imports("from feedhelm_mcp.safety.facade import GraphWriter") == [
        "feedhelm_mcp.safety.facade"
    ]
    assert writer_imports("from feedhelm_mcp.services.comments import list_comments") == []
