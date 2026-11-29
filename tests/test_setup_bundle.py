"""One-file bundle: deterministic, fence-safe, sanitized, and never out of date with the skill."""

import importlib.util
import re
from pathlib import Path
from types import ModuleType

from feedhelm_mcp.setup.core.bundle import INSTALL_LINES, build_bundle
from feedhelm_mcp.setup.skill_files import load_skill_files

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "docs" / "bundle" / "feedhelm-connect-bundle.md"
RULES = "## Hard rules\n\n1. NEVER type or read passwords.\n\n## Other\n"
FILES = {
    "references/b.md": "bee\n",
    "SKILL.md": "# skill\n" + RULES,
    "references/a.md": "ay\n",
}


def skill_strings() -> dict[str, str]:
    return {name: data.decode("utf-8") for name, data in load_skill_files().items()}


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_bundle_script", ROOT / "scripts" / "build_bundle.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_deterministic() -> None:
    assert build_bundle(FILES, INSTALL_LINES) == build_bundle(
        dict(reversed(list(FILES.items()))), INSTALL_LINES
    )


def test_crlf_is_normalized_to_lf() -> None:
    crlf = {name: text.replace("\n", "\r\n") for name, text in FILES.items()}
    out = build_bundle(crlf, INSTALL_LINES)
    assert "\r" not in out
    assert out == build_bundle(FILES, INSTALL_LINES)


def test_file_order_skill_first_then_references_alphabetical() -> None:
    out = build_bundle(FILES, INSTALL_LINES)
    positions = [
        out.index(f"## FILE: {name}\n") for name in ("SKILL.md", "references/a.md", "references/b.md")
    ]
    assert positions == sorted(positions)


def test_every_file_appears_exactly_once() -> None:
    out = build_bundle(skill_strings(), INSTALL_LINES)
    for name in skill_strings():
        assert out.count(f"\n## FILE: {name}\n") == 1, name


def fence_after(out: str, name: str) -> str:
    line = out.split(f"## FILE: {name}\n", 1)[1].lstrip("\n").splitlines()[0]
    return re.match(r"`+", line).group(0)  # type: ignore[union-attr]


def test_fence_length_with_no_backticks_is_three() -> None:
    assert fence_after(build_bundle({"SKILL.md": "plain\n"}, INSTALL_LINES), "SKILL.md") == "```"


def test_fence_grows_past_inner_runs() -> None:
    assert len(fence_after(build_bundle({"SKILL.md": "a\n```\nb\n```\n"}, INSTALL_LINES), "SKILL.md")) >= 4
    assert len(fence_after(build_bundle({"SKILL.md": "x `````` y\n"}, INSTALL_LINES), "SKILL.md")) >= 7


def test_closing_fence_equals_opening() -> None:
    out = build_bundle({"SKILL.md": "a\n````\nb\n"}, INSTALL_LINES)
    fence = fence_after(out, "SKILL.md")
    assert out.rstrip("\n").endswith("\n" + fence)


def test_preamble_bilingual_pt_br_first_with_rules_and_install() -> None:
    out = build_bundle(FILES, INSTALL_LINES)
    assert out.index("(pt-BR)") < out.index("(EN)")
    assert "NEVER type or read passwords" in out.split("## FILE: SKILL.md")[0]
    for line in INSTALL_LINES:
        assert line in out
    lowered = out.split("## FILE: SKILL.md")[0].lower()
    assert "never run" in lowered and "credentials" in lowered
    assert "terminal" in lowered
    assert ".claude/skills/feedhelm-connect" in lowered


def test_real_bundle_has_no_personal_or_forbidden_content() -> None:
    out = build_bundle(skill_strings(), INSTALL_LINES)
    lowered = out.lower()
    for term in ("/users/", "/home/", "pbpaste", "sed -i", "cat .env", "curl"):
        assert term not in lowered, term
    for match in re.findall(r"@[A-Za-z0-9._-]+", out):
        assert match in ("@example.com", "@example.org"), match


def test_install_lines_use_the_published_package() -> None:
    joined = "\n".join(INSTALL_LINES)
    assert "feedhelm-mcp" in joined and "feedhelm setup" in joined
    assert "not published" not in joined.lower()
    assert "on PyPI" in joined


def test_bundle_is_current() -> None:
    expected = build_bundle(skill_strings(), INSTALL_LINES)
    assert BUNDLE.read_text(encoding="utf-8") == expected, "run: uv run python scripts/build_bundle.py"


def test_script_writes_and_checks(tmp_path: Path) -> None:
    script = load_script()
    target = tmp_path / "out" / "bundle.md"
    assert script.run(target, check=True) == 1
    assert not target.exists()
    assert script.run(target, check=False) == 0
    assert target.read_text(encoding="utf-8") == build_bundle(skill_strings(), INSTALL_LINES)
    assert script.run(target, check=True) == 0
    target.write_text("stale", encoding="utf-8")
    assert script.run(target, check=True) == 1
