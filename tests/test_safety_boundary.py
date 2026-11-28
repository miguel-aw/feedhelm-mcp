"""Static proof that model-facing code cannot reach the confirm-token issuer."""

import ast
import re
from pathlib import Path

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime

PKG = Path(__file__).resolve().parent.parent / "src" / "feedhelm_mcp"
ISSUER = "tokens_issue"
FORBIDDEN_NAME = re.compile(r"issue|mint|approve|token_issue", re.IGNORECASE)


def _server_side_files() -> list[Path]:
    files = sorted((PKG / "tools").rglob("*.py"))
    for rel in ("mcp_server.py", "app.py", "safety/guard.py", "safety/wiring.py"):
        if (PKG / rel).is_file():
            files.append(PKG / rel)
    return files


def issuer_references(source: str) -> list[str]:
    """Every way a module could name the issuer: import, from-import, dynamic string."""
    hits: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            hits += [a.name for a in node.names if ISSUER in a.name]
        elif isinstance(node, ast.ImportFrom):
            if node.module and ISSUER in node.module:
                hits.append(node.module)
            hits += [a.name for a in node.names if ISSUER in a.name]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and ISSUER in node.value:
            hits.append(node.value)
    return hits


def test_server_side_modules_never_reference_the_issuer() -> None:
    files = _server_side_files()
    assert len(files) > 5
    offenders = {f.name: issuer_references(f.read_text()) for f in files if issuer_references(f.read_text())}
    assert offenders == {}


def test_only_cli_may_import_the_issuer() -> None:
    allowed = {"safety/tokens_issue.py"}
    for path in PKG.rglob("*.py"):
        rel = path.relative_to(PKG).as_posix()
        if issuer_references(path.read_text()) and not rel.startswith("cli/") and rel not in allowed:
            raise AssertionError(f"{rel} references the token issuer")


def test_rule_detects_planted_snippets() -> None:
    assert issuer_references("import feedhelm_mcp.safety.tokens_issue")
    assert issuer_references("from feedhelm_mcp.safety.tokens_issue import issue")
    assert issuer_references("from feedhelm_mcp.safety import tokens_issue")
    assert issuer_references("import importlib\nimportlib.import_module('feedhelm_mcp.safety.tokens_issue')")
    assert issuer_references("__import__('feedhelm_mcp.safety.tokens_issue')")
    assert issuer_references("import os") == []


def test_no_registered_tool_or_parameter_can_issue(read_runtime: ReadRuntime) -> None:
    specs = build_read_specs(read_runtime, load_settings(), "0.1.0")
    import inspect

    assert specs
    for spec in specs:
        assert not FORBIDDEN_NAME.search(spec.name), spec.name
        for param in inspect.signature(spec.fn).parameters:
            assert not FORBIDDEN_NAME.search(param), f"{spec.name}.{param}"
