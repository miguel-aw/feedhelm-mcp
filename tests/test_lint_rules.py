"""Prove ruff T20 flags print() in package code, except in cli/output.py."""

import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PRINT_LINE = 'print("x")\n'


def _ruff_t20(cwd: Path, target: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--select",
            "T20",
            "--output-format",
            "concise",
            target,
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def _project_copy(tmp_path: Path, relative: str) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    shutil.copy(REPO_ROOT / "pyproject.toml", root / "pyproject.toml")
    target = root / relative
    target.parent.mkdir(parents=True)
    target.write_text(PRINT_LINE, encoding="utf-8")
    return root


def test_print_in_package_is_flagged(tmp_path: Path) -> None:
    root = _project_copy(tmp_path, "src/feedhelm_mcp/somewhere.py")
    result = _ruff_t20(root, "src")
    assert result.returncode != 0
    assert "T201" in result.stdout


def test_print_in_cli_output_is_allowed(tmp_path: Path) -> None:
    root = _project_copy(tmp_path, "src/feedhelm_mcp/cli/output.py")
    result = _ruff_t20(root, "src")
    assert "T201" not in result.stdout
    assert result.returncode == 0


def test_project_tree_has_no_t20_violations() -> None:
    result = _ruff_t20(REPO_ROOT, "src")
    assert result.returncode == 0, result.stdout
