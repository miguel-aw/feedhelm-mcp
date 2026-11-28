"""Only mcp_server.py may import the MCP SDK (mcp or mcp_types)."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
ALLOWED = SRC / "feedhelm_mcp" / "mcp_server.py"
SDK_ROOTS = ("mcp", "mcp_types")


def _is_sdk(module: str) -> bool:
    return module.split(".")[0] in SDK_ROOTS


def _sdk_imports(path: Path) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if _is_sdk(a.name)]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and _is_sdk(node.module):
            found.append(node.module)
    return found


def test_only_mcp_server_imports_the_sdk() -> None:
    offenders = {
        str(p.relative_to(ROOT)): imports
        for p in SRC.rglob("*.py")
        if p != ALLOWED and (imports := _sdk_imports(p))
    }
    assert offenders == {}


def test_adapter_actually_imports_the_sdk() -> None:
    assert _sdk_imports(ALLOWED)


def test_no_mcp_subpackage_shadows_the_sdk() -> None:
    assert not (SRC / "feedhelm_mcp" / "mcp").exists()


def test_setup_help_does_not_load_the_sdk() -> None:
    import os
    import subprocess
    import sys

    code = (
        "import sys; from feedhelm_mcp.cli.main import main; rc = main(['setup', '--help']); "
        "bad = [m for m in sys.modules if m == 'mcp' or m.startswith('mcp.') or m == 'mcp_types']; "
        "sys.exit(rc or (1 if bad else 0))"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("FEEDHELM_")}
    env["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
    proc = subprocess.run([sys.executable, "-c", code], env=env, check=False, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "setup" in proc.stdout


def _isolated_env(tmp_path: object) -> dict[str, str]:
    import os
    from pathlib import Path

    base = Path(str(tmp_path))
    env = {k: v for k, v in os.environ.items() if not k.startswith("FEEDHELM_")}
    env.update(
        HOME=str(base / "home"),
        XDG_CONFIG_HOME=str(base / "xdg"),
        XDG_STATE_HOME=str(base / "state"),
        PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring",
    )
    for name in ("home", "xdg", "state"):
        (base / name).mkdir(exist_ok=True)
    return env


def test_runner_help_and_tick_do_not_load_the_sdk(tmp_path: object) -> None:
    import subprocess
    import sys

    probe = "bad = [m for m in sys.modules if m == 'mcp' or m.startswith('mcp.') or m == 'mcp_types']; "
    for argv in (["runner", "--help"], ["runner", "tick"]):
        code = (
            f"import sys; from feedhelm_mcp.cli.main import main; rc = main({argv!r}); "
            f"{probe}sys.exit(rc or (1 if bad else 0))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            env=_isolated_env(tmp_path),
            check=False,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr
        if argv[-1] == "tick":
            assert proc.stdout == ""
