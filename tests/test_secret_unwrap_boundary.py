"""Static proof of where secrets are unwrapped and where input_token may appear."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "feedhelm_mcp"

UNWRAP_ALLOWLIST: dict[str, int] = {
    "graph/client.py": 2,
    "credentials/store.py": 1,
    "publish/bucket.py": 2,
    "publish/object_store.py": 4,
    "publish/resumable.py": 1,
}
INPUT_TOKEN_FILES = {"redact/redactor.py", "graph/client.py"}
CLIENT_INPUT_TOKEN_SCOPES = {"<module:FORBIDDEN_PARAMS>", "inspect_token", "_build"}
MCP_SIDE_NAMES = {"inspect_token", "get_secret", "presence"}


def _rel(path: Path) -> str:
    return path.relative_to(PKG).as_posix()


def count_unwraps(source: str) -> int:
    return sum(
        1
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get_secret_value"
    )


def unwrap_violations(files: dict[str, str]) -> list[str]:
    out = []
    for rel, source in files.items():
        found = count_unwraps(source)
        if found != UNWRAP_ALLOWLIST.get(rel, 0):
            out.append(f"{rel}: {found} unwrap call(s), allowed {UNWRAP_ALLOWLIST.get(rel, 0)}")
    return out


def _constants_with(tree: ast.AST, needle: str) -> list[ast.Constant]:
    return [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and needle in n.value
    ]


def input_token_scopes(source: str) -> set[str]:
    """Names of the enclosing scopes (function name or module-level assignment) using the string."""
    tree = ast.parse(source)
    scopes: set[str] = set()
    for top in tree.body:
        if not _constants_with(top, "input_token"):
            continue
        if isinstance(top, ast.FunctionDef | ast.AsyncFunctionDef):
            scopes.add(top.name)
        elif isinstance(top, ast.ClassDef):
            for member in top.body:
                if _constants_with(member, "input_token"):
                    scopes.add(getattr(member, "name", "<class-level>"))
        elif isinstance(top, ast.Assign | ast.AnnAssign):
            target = top.targets[0] if isinstance(top, ast.Assign) else top.target
            scopes.add(f"<module:{getattr(target, 'id', '?')}>")
        else:
            scopes.add("<module>")
    return scopes


def referenced_names(source: str, names: set[str]) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name) and node.id in names:
            found.add(node.id)
        elif isinstance(node, ast.Attribute) and node.attr in names:
            found.add(node.attr)
        elif isinstance(node, ast.alias) and node.name in names:
            found.add(node.name)
    return found


def _all_sources() -> dict[str, str]:
    return {_rel(p): p.read_text(encoding="utf-8") for p in PKG.rglob("*.py")}


def _mcp_side() -> dict[str, str]:
    return {
        rel: src
        for rel, src in _all_sources().items()
        if rel in {"mcp_server.py", "app.py"} or rel.startswith("tools/")
    }


def test_unwrap_only_in_allowlist_with_exact_counts() -> None:
    assert unwrap_violations(_all_sources()) == []


def test_input_token_only_in_allowed_files() -> None:
    offenders = [
        rel
        for rel, src in _all_sources().items()
        if _constants_with(ast.parse(src), "input_token") and rel not in INPUT_TOKEN_FILES
    ]
    assert offenders == []


def test_input_token_in_client_only_in_allowed_scopes() -> None:
    scopes = input_token_scopes((PKG / "graph" / "client.py").read_text(encoding="utf-8"))
    assert scopes, "client.py must mention input_token somewhere"
    assert scopes <= CLIENT_INPUT_TOKEN_SCOPES, scopes


def test_mcp_side_never_references_credential_functions() -> None:
    sources = _mcp_side()
    assert "mcp_server.py" in sources and "app.py" in sources
    offenders = {
        rel: sorted(hit) for rel, src in sources.items() if (hit := referenced_names(src, MCP_SIDE_NAMES))
    }
    assert offenders == {}


WRITE_PATH_MODULES = ("feedhelm_mcp.credentials.store", "feedhelm_mcp.cli.credentials")


def imported_modules(source: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{a.name}" for a in node.names)
    return found


def test_mcp_side_never_imports_the_credential_write_path() -> None:
    offenders = {
        rel: sorted(imported_modules(src) & set(WRITE_PATH_MODULES)) for rel, src in _mcp_side().items()
    }
    assert {k: v for k, v in offenders.items() if v} == {}


def test_import_scanner_detects_write_path() -> None:
    assert imported_modules("from feedhelm_mcp.credentials import store\n") >= {
        "feedhelm_mcp.credentials.store"
    }
    assert imported_modules("import feedhelm_mcp.cli.credentials\n") == {"feedhelm_mcp.cli.credentials"}


def test_scanners_detect_violations() -> None:
    bad = "def f(s):\n    return s.get_secret_value()\n"
    assert unwrap_violations({"other.py": bad}) != []
    assert unwrap_violations({"graph/client.py": bad}) != []
    assert input_token_scopes('def sneaky():\n    return {"input_token": 1}\n') == {"sneaky"}
    assert referenced_names("from x import inspect_token\n", MCP_SIDE_NAMES) == {"inspect_token"}
    assert referenced_names("ctx.provider.get_secret('a')\n", MCP_SIDE_NAMES) == {"get_secret"}
