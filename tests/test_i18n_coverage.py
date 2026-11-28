"""Every message key used in src exists in both languages; fix hints stay plain; layering holds."""

import ast
import re
from pathlib import Path

from feedhelm_mcp.i18n.catalog import KEY_PATTERN, MESSAGES

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "feedhelm_mcp"
JARGON = re.compile(r"\b(OAuth|endpoint|scope|Graph|HTTP|JSON)\b", re.IGNORECASE)
SETUP_JARGON = re.compile(r"\b(OAuth|endpoint|scope|Graph|HTTP|JSON|System User|portfolio)\b", re.IGNORECASE)
ALLOW_JARGON: frozenset[str] = frozenset()
COMMAND_NAMES = ("feedhelm", "credentials set token", "doctor", "verify", "setup")
CORE_DIRS = ("graph", "services", "setup/core", "safety", "publish", "engage", "scheduling", "autoreply")
SHELL_PREFIXES = ("feedhelm_mcp.i18n", "feedhelm_mcp.cli")


def key_literals(source: str) -> set[str]:
    return {
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and KEY_PATTERN.match(node.value)
    }


def missing_keys(source: str) -> set[str]:
    return {
        key
        for key in key_literals(source)
        if key not in MESSAGES or not all(MESSAGES[key].get(lang) for lang in ("en", "pt-BR"))  # type: ignore[call-overload]
    }


def shell_imports(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name.startswith(SHELL_PREFIXES)]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.startswith(SHELL_PREFIXES):
                found.append(node.module)
            elif node.module == "feedhelm_mcp" and any(a.name in ("i18n", "cli") for a in node.names):
                found.append(node.module)
    return found


def test_every_key_literal_in_src_is_in_the_catalog() -> None:
    offenders = {
        p.relative_to(ROOT).as_posix(): sorted(m)
        for p in PKG.rglob("*.py")
        if (m := missing_keys(p.read_text(encoding="utf-8")))
    }
    assert offenders == {}


def test_catalog_keys_match_pattern() -> None:
    assert [k for k in MESSAGES if not KEY_PATTERN.match(k)] == []


def test_fix_hints_have_no_jargon_in_main_sentence() -> None:
    hits = []
    for key, entry in MESSAGES.items():
        if not key.startswith("fix."):
            continue
        for lang, text in entry.items():
            first = text.split("\n", 1)[0]
            if match := JARGON.search(first):
                hits.append(f"{key}[{lang}]: {match.group(0)}")
    assert hits == []


def jargon_hits(messages: dict[str, dict[str, str]]) -> list[str]:
    hits = []
    for key, entry in messages.items():
        if key.startswith("fix."):
            pattern = JARGON
        elif key.startswith("setup.") and key not in ALLOW_JARGON:
            pattern = SETUP_JARGON
        else:
            continue
        for lang, text in entry.items():
            first = text.split("\n", 1)[0]
            if match := pattern.search(first):
                hits.append(f"{key}[{lang}]: {match.group(0)}")
    return hits


def copied_or_empty(messages: dict[str, dict[str, str]]) -> list[str]:
    def strip(text: str) -> str:
        for name in COMMAND_NAMES:
            text = text.replace(name, "")
        return " ".join(text.split())

    return [
        key
        for key, entry in messages.items()
        if key.startswith("setup.")
        and (not entry.get("pt-BR") or strip(entry["pt-BR"]) == strip(entry.get("en", "")))
    ]


def test_setup_messages_plain_in_first_sentence() -> None:
    assert jargon_hits(MESSAGES) == []  # type: ignore[arg-type]


def test_setup_messages_pt_br_differs_from_english() -> None:
    assert copied_or_empty(MESSAGES) == []  # type: ignore[arg-type]


def test_setup_guards_detect_violations() -> None:
    planted = {
        "setup.a": {"en": "Run feedhelm doctor", "pt-BR": "Run feedhelm doctor"},
        "setup.b": {"en": "Run it", "pt-BR": ""},
        "setup.c": {"en": "Create a Business portfolio first", "pt-BR": "Crie um portfólio"},
        "setup.d": {"en": "Uses OAuth now", "pt-BR": "Usa OAuth agora"},
        "setup.ok": {"en": "All good", "pt-BR": "Tudo certo"},
    }
    assert copied_or_empty(planted) == ["setup.a", "setup.b"]
    assert jargon_hits(planted) == ["setup.c[en]: portfolio", "setup.d[en]: OAuth", "setup.d[pt-BR]: OAuth"]


def test_setup_core_dir_is_checked() -> None:
    assert "setup/core" in CORE_DIRS and (PKG / "setup" / "core").is_dir()


def test_core_layers_do_not_import_shell_text() -> None:
    offenders = {}
    for name in CORE_DIRS:
        for p in (PKG / name).rglob("*.py") if (PKG / name).exists() else []:
            if found := shell_imports(p.read_text(encoding="utf-8")):
                offenders[p.relative_to(ROOT).as_posix()] = found
    assert offenders == {}


def test_scanners_detect_violations() -> None:
    assert KEY_PATTERN.match("setup.register.desktop.done")
    assert not KEY_PATTERN.match("other.x")
    assert missing_keys('x = "fix.no_such_key_anywhere"') == {"fix.no_such_key_anywhere"}
    assert missing_keys('x = "fix.unknown"') == set()
    assert shell_imports("from feedhelm_mcp.i18n.catalog import t") == ["feedhelm_mcp.i18n.catalog"]
    assert shell_imports("import feedhelm_mcp.cli.output") == ["feedhelm_mcp.cli.output"]
    assert shell_imports("from feedhelm_mcp import i18n") == ["feedhelm_mcp"]
    assert shell_imports("import json") == []


def test_safety_is_a_core_dir_and_its_shell_imports_are_caught(tmp_path: Path) -> None:
    assert "safety" in CORE_DIRS
    offender = tmp_path / "bad.py"
    offender.write_text("from feedhelm_mcp.cli.output import emit\nfrom feedhelm_mcp.i18n.catalog import t\n")
    assert shell_imports(offender.read_text(encoding="utf-8")) == [
        "feedhelm_mcp.cli.output",
        "feedhelm_mcp.i18n.catalog",
    ]


def test_catalog_accepts_phase5_prefixes() -> None:
    for key in ("write.x", "audit.x", "approve.x", "limits.x"):
        assert KEY_PATTERN.match(key)


PHASE5_PREFIXES = ("write.", "audit.", "approve.", "limits.")
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def _phase5_keys() -> list[str]:
    return [k for k in MESSAGES if k.startswith(PHASE5_PREFIXES)]


def test_phase5_keys_exist_in_both_languages_with_matching_placeholders() -> None:
    keys = _phase5_keys()
    assert len(keys) > 30
    for key in keys:
        en, pt = MESSAGES[key]["en"], MESSAGES[key]["pt-BR"]  # type: ignore[index]
        assert en.strip() and pt.strip(), key
        assert en != pt, key
        assert set(PLACEHOLDER.findall(en)) == set(PLACEHOLDER.findall(pt)), key


def test_phase5_messages_avoid_technical_jargon() -> None:
    offenders = [
        key
        for key in _phase5_keys()
        for lang in ("en", "pt-BR")
        if JARGON.search(MESSAGES[key][lang])  # type: ignore[index]
    ]
    assert offenders == []


def test_phase5_keys_used_in_src_are_all_defined() -> None:
    used = {
        key
        for path in PKG.rglob("*.py")
        for key in key_literals(path.read_text(encoding="utf-8"))
        if key.startswith(PHASE5_PREFIXES)
    }
    assert used and used <= set(MESSAGES)
    assert {"limits.caption_edit", "write.cap_reached", "write.audit_unavailable"} <= used | set(MESSAGES)


def test_engage_prefix_is_a_valid_key_prefix() -> None:
    assert KEY_PATTERN.match("engage.dm_window_closed")
    assert not KEY_PATTERN.match("Engage.x")
    assert not KEY_PATTERN.match("engage.")


def test_publish_prefix_is_a_valid_key_prefix() -> None:
    assert KEY_PATTERN.match("publish.example_key")


def test_every_publish_and_limits_message_has_both_languages() -> None:
    offenders = [
        key
        for key, entry in MESSAGES.items()
        if key.startswith(("publish.", "limits.")) and not all(entry.get(lang) for lang in ("en", "pt-BR"))  # type: ignore[attr-defined]
    ]
    assert offenders == []


def test_unverified_notes_say_so_in_both_languages() -> None:
    for key in ("publish.resumable_unverified", "limits.resumable_upload"):
        assert "UNVERIFIED" in MESSAGES[key]["en"] and "NÃO VERIFICADO" in MESSAGES[key]["pt-BR"]  # type: ignore[index]


def test_sched_prefix_is_a_valid_key_prefix() -> None:
    assert KEY_PATTERN.match("sched.queued")
    assert not KEY_PATTERN.match("schedx.queued")


def test_scheduling_is_a_core_dir() -> None:
    assert "scheduling" in CORE_DIRS and (PKG / "scheduling").is_dir()


def test_base_sched_time_keys_exist_in_both_languages_without_jargon() -> None:
    keys = [
        "sched.timezone_needed",
        "sched.time_bad_format",
        "sched.time_does_not_exist",
        "sched.time_ambiguous_note",
        "sched.time_too_soon",
        "sched.time_too_far",
        "sched.when",
        *(f"sched.weekday.{i}" for i in range(7)),
        *(f"sched.month.{i}" for i in range(1, 13)),
    ]
    for key in keys:
        entry = MESSAGES[key]
        assert entry["en"] and entry["pt-BR"], key  # type: ignore[index]
        for text in entry.values():
            assert not JARGON.search(text), key
