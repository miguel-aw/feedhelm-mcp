"""Static checks of the packaging metadata (no build, no network)."""

import ast
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
META = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
PROJECT = META["project"]


def _imports_boto(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        if any(n.split(".")[0] in {"boto3", "botocore"} for n in names):
            return True
    return False


def test_distribution_name_is_the_decided_one() -> None:
    assert PROJECT["name"] == "feedhelm-mcp"


def test_optional_extras_are_exactly_keyring_and_s3() -> None:
    assert set(PROJECT["optional-dependencies"]) == {"keyring", "s3"}


def test_s3_extra_pins_boto3_range() -> None:
    assert PROJECT["optional-dependencies"]["s3"] == ["boto3>=1.44,<2"]


def test_keyring_extra_unchanged() -> None:
    assert PROJECT["optional-dependencies"]["keyring"] == ["keyring>=25.7,<26"]


def test_extras_never_in_core_dependencies() -> None:
    for dep in PROJECT["dependencies"]:
        assert not dep.startswith(("boto3", "botocore", "keyring"))


def test_console_script_is_feedhelm_mcp() -> None:
    assert PROJECT["scripts"] == {"feedhelm": "feedhelm_mcp.cli.main:main"}


def test_wheel_packages_and_py_typed() -> None:
    assert META["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == ["src/feedhelm_mcp"]
    assert (ROOT / "src" / "feedhelm_mcp" / "py.typed").is_file()


LAZY_BOTO_FILE = ROOT / "src" / "feedhelm_mcp" / "publish" / "object_store.py"


def _module_level_source(source: str) -> str:
    """Only the statements that run at import time (imports nested in functions are dropped)."""
    tree = ast.parse(source)
    tree.body = [
        n for n in tree.body if not isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    ]
    return ast.unparse(tree)


def test_no_source_imports_boto_at_import_time() -> None:
    for path in (ROOT / "src").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if path == LAZY_BOTO_FILE:
            assert not _imports_boto(_module_level_source(source)), path
        else:
            assert not _imports_boto(source), path


def test_only_the_object_store_imports_boto_and_only_lazily() -> None:
    assert _imports_boto(LAZY_BOTO_FILE.read_text(encoding="utf-8"))
    assert not _imports_boto(_module_level_source(LAZY_BOTO_FILE.read_text(encoding="utf-8")))


def test_boto_scanner_detects_planted_import() -> None:
    assert _imports_boto("import boto3\n")
    assert _imports_boto("from botocore.config import Config\n")
    assert not _imports_boto("import httpx\n")


def _package_check() -> object:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "package_check_script", ROOT / "scripts" / "package_check.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SKILL_PREFIX = "feedhelm_mcp/setup/skill/feedhelm-connect/"


def _expected_skill_members() -> list[str]:
    folder = ROOT / "src" / "feedhelm_mcp" / "setup" / "skill" / "feedhelm-connect"
    return sorted(SKILL_PREFIX + p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def test_missing_skill_members_empty_for_a_full_list() -> None:
    module = _package_check()
    full = ["feedhelm_mcp/__init__.py", *_expected_skill_members()]
    assert module.missing_skill_members(full) == []  # type: ignore[attr-defined]


def test_missing_skill_members_reports_skill_md() -> None:
    module = _package_check()
    names = [n for n in _expected_skill_members() if not n.endswith("/SKILL.md")]
    assert module.missing_skill_members(names) == [SKILL_PREFIX + "SKILL.md"]  # type: ignore[attr-defined]


def test_skill_members_include_references_and_skill_md() -> None:
    members = _expected_skill_members()
    assert SKILL_PREFIX + "SKILL.md" in members
    assert any("/references/" in m for m in members)


def test_no_skill_member_path_is_forbidden() -> None:
    module = _package_check()
    forbidden = module.FORBIDDEN_PARTS  # type: ignore[attr-defined]
    for member in _expected_skill_members():
        assert not any(part in member for part in forbidden), member


def test_setup_help_problem_accepts_the_real_help(capsys: pytest.CaptureFixture[str]) -> None:
    from feedhelm_mcp.cli.main import main

    assert main(["setup", "--help"]) == 0
    module = _package_check()
    assert module.setup_help_problem(0, capsys.readouterr().out) is None  # type: ignore[attr-defined]


def test_setup_help_problem_reports_failures() -> None:
    module = _package_check()
    assert module.setup_help_problem(2, "") == "exit code 2"  # type: ignore[attr-defined]
    assert "does not describe" in module.setup_help_problem(0, "usage: other")  # type: ignore[attr-defined,operator]


def test_expected_tools_are_derived_from_the_registry(read_runtime: object) -> None:
    from feedhelm_mcp.config.settings import load_settings
    from feedhelm_mcp.tools.registry import build_read_specs

    module = _package_check()
    derived = module.expected_tools()  # type: ignore[attr-defined]
    registered = {s.name for s in build_read_specs(read_runtime, load_settings(), "0.1.0")}  # type: ignore[arg-type]
    assert derived == frozenset(registered)
    assert {"list_audit_log", "get_write_limits"} <= derived


def _sdist(*rel: str) -> list[str]:
    return ["pkg-0.1.0", *(f"pkg-0.1.0/{r}" for r in rel)]


ALLOWED_SDIST = (
    "src/feedhelm_mcp/__init__.py",
    "tests/test_x.py",
    "docs/en/setup.md",
    "scripts/package_check.py",
    "README.md",
    "README.pt-BR.md",
    "LICENSE",
    "CHANGELOG.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
    ".env.example",
    "pyproject.toml",
    ".gitignore",
    "PKG-INFO",
)


def test_sdist_problems_accepts_the_allowed_members() -> None:
    assert _package_check().sdist_problems(_sdist(*ALLOWED_SDIST)) == []  # type: ignore[attr-defined]


@pytest.mark.parametrize("name", ["Makefile", "uv.lock"])
def test_sdist_problems_flags_unexpected_top_level(name: str) -> None:
    problems = _package_check().sdist_problems(_sdist("README.md", name))  # type: ignore[attr-defined]
    assert problems == [f"unexpected member: {name}"]


@pytest.mark.parametrize(
    "name",
    [".planning/STATE.md", "BRIEF.md", "CLAUDE.md", ".denylist.local", ".claude/settings.json", "temp/x"],
)
def test_sdist_problems_flags_forbidden_members(name: str) -> None:
    problems = _package_check().sdist_problems(_sdist(name))  # type: ignore[attr-defined]
    assert f"forbidden member: {name}" in problems


def test_wheel_forbidden_parts_include_claude_files() -> None:
    parts = _package_check().FORBIDDEN_PARTS  # type: ignore[attr-defined]
    assert "CLAUDE.md" in parts and ".claude/" in parts


def test_description_has_the_sanctioned_wording() -> None:
    description = PROJECT["description"]
    assert "Unofficial" in description and "for Instagram" in description
    assert "not affiliated with Meta" in description
    assert not any(c.startswith("License ::") for c in PROJECT.get("classifiers", []))
    assert "urls" not in PROJECT


def test_sdist_include_ships_docs_and_scripts() -> None:
    include = META["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    for entry in ("docs", "scripts", ".env.example", "README.pt-BR.md", "SECURITY.md"):
        assert entry in include


def test_readmes_carry_the_not_affiliated_sentence_in_their_language() -> None:
    root = Path(__file__).resolve().parent.parent
    en = (root / "README.md").read_text(encoding="utf-8")
    pt = (root / "README.pt-BR.md").read_text(encoding="utf-8")
    assert "Not affiliated with, endorsed by or sponsored by Meta" in en
    assert "Não é afiliado, endossado nem patrocinado pela Meta" in pt
