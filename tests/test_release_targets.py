"""Static and fail-closed checks of the release make targets and the gitleaks config.

Nothing here publishes, pushes or touches a real state directory: gitleaks is faked with a stub in a
temp directory, and the real recipes only run as far as their first guard.
"""

import os
import re
import shutil
import stat
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MAKEFILE = (ROOT / "Makefile").read_text(encoding="utf-8")
MAKE = shutil.which("make") or "/usr/bin/make"
FORBIDDEN = re.compile(
    r"git push|(^|[\s;&|(])gh[\s]|twine upload|uv publish|git remote|git clone", re.MULTILINE
)


def recipe(target: str) -> str:
    """The text of one target (its prerequisites line and recipe lines)."""
    lines = MAKEFILE.splitlines()
    start = next(i for i, ln in enumerate(lines) if re.match(rf"{re.escape(target)}:", ln))
    out = [lines[start]]
    for ln in lines[start + 1 :]:
        if ln and not ln.startswith(("\t", " ")):
            break
        out.append(ln)
    return "\n".join(out)


def run_make(
    *args: str, cwd: Path, path_dirs: list[Path], env_extra: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = {"PATH": os.pathsep.join(str(p) for p in path_dirs), "HOME": str(cwd)}
    env.update(env_extra or {})
    return subprocess.run(
        [MAKE, "-f", str(ROOT / "Makefile"), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def bare(tmp_path: Path) -> tuple[Path, list[Path]]:
    """A working dir with no .denylist.local and a PATH that has only the basic tools."""
    work = tmp_path / "work"
    work.mkdir()
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("mktemp", "rm", "tar", "mkdir", "cat", "test", "echo"):
        found = shutil.which(name)
        if found:
            (tools / name).symlink_to(found)
    return work, [tools]


def fake_gitleaks(directory: Path) -> None:
    stub = directory / "gitleaks"
    stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)


def test_targets_are_phony() -> None:
    phony = MAKEFILE.splitlines()[0]
    assert phony.startswith(".PHONY:")
    assert "release" in phony.split() and "release-scan" in phony.split()


def test_no_recipe_pushes_or_publishes() -> None:
    assert FORBIDDEN.search(MAKEFILE) is None


def test_forbidden_pattern_catches_planted_lines() -> None:
    for planted in (
        "\tgit push origin main",
        "\tgh repo create x",
        "\tuvx twine upload dist/*",
        "\tuv publish",
    ):
        assert FORBIDDEN.search(planted), planted


def test_release_scan_checks_before_it_scans() -> None:
    header = recipe("release-scan").splitlines()[0]
    assert header.index("release-scan-args") < header.index("release-prereqs")
    prereqs = recipe("release-prereqs")
    assert "command -v gitleaks" in prereqs and ".denylist.local" in prereqs
    assert "brew install gitleaks" in prereqs and "exit 1" in prereqs
    assert "$(OUT)" in recipe("release-scan-args")
    assert "denylist_scan.py" not in prereqs


def test_release_scan_runs_every_scan_with_redaction() -> None:
    text = recipe("release-scan")
    for needle in (
        "--terms .denylist.local",
        "--history",
        "--files",
        "gitleaks dir",
        "gitleaks git",
        "uv build",
        "tar ",
        "--redact",
        "--no-banner",
        "mktemp",
    ):
        assert needle in text, needle
    assert text.count("gitleaks dir") >= 2  # the tree and the extracted sdist
    assert "--report-path" not in text or "$$work" in text  # reports only go to the temp dir


def test_release_runs_checks_then_builds_then_scans_locally() -> None:
    text = recipe("release")
    for prerequisite in ("check", "typecheck", "package-check"):
        assert prerequisite in text.splitlines()[0]
    assert "build_release.py init" in text
    assert "release-scan" in text
    assert text.index("build_release.py init") < text.index("release-scan")
    # the release tree's own package check runs in a temp environment so the tree stays clean
    assert "UV_PROJECT_ENVIRONMENT" in text and "--locked" in text and "mktemp -d" in text


def test_scan_stays_tolerant_and_says_why() -> None:
    text = recipe("scan")
    assert "gitleaks not installed" in text and "make release-scan" in text
    assert "exit 1" not in text


# The only allowlist regexes that may exist besides the CANARY ones: exact, reviewed false positives
# (a call that forwards its own confirm_token and idempotency_key, and fixed fake values in tests).
# A new entry needs a review here; nothing broader is accepted.
REVIEWED_FALSE_POSITIVES = frozenset(
    {
        r'(?i)idempotency_key"?\s*[:=]\s*"key-12345678"',
        r'FAKE_TOKEN\s*=\s*"Qw3rTy9uIoPaSdFgHjKl_Z"',
        r'PUBLISH_TOKEN_FRAG,\s*"AbC123dEf456GhI789jKl0"',
        r'secret\s*=\s*"0123456789abcdef0123456789abcdef"',
        r"confirm_token=confirm_token,\s*idempotency_key=idempotency_key",
    }
)


def test_gitleaks_config_extends_defaults_and_is_narrow() -> None:
    raw = (ROOT / ".gitleaks.toml").read_text(encoding="utf-8")
    config = tomllib.loads(raw)
    assert config["extend"]["useDefault"] is True
    assert "useDefault = true" in raw
    allowlists = config["allowlists"]
    assert allowlists, "expected at least the canary allowlist"
    for block in allowlists:
        assert "paths" not in block, "path allowlists are not allowed"
        assert block["regexes"]
        for regex in block["regexes"]:
            assert "CANARY" in regex.upper() or regex in REVIEWED_FALSE_POSITIVES, regex
        for regex in block["regexes"]:
            re.compile(regex)
    assert "tests/" not in raw.replace("tests/fakes", "")


def test_release_scan_requires_out() -> None:
    result = subprocess.run(
        [MAKE, "release-scan"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        # Drop the flags a parent make passes down (make release OUT=...), or they override OUT.
        env={
            **{
                k: v
                for k, v in os.environ.items()
                if k not in {"MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "MAKELEVEL"}
            },
            "OUT": "",
        },
    )
    assert result.returncode != 0
    assert "usage: make release-scan OUT=" in result.stdout + result.stderr


def test_release_scan_fails_closed_without_gitleaks(bare: tuple[Path, list[Path]], tmp_path: Path) -> None:
    work, path = bare
    (work / ".denylist.local").write_text("placeholder-term-for-test\n", encoding="utf-8")
    result = run_make("release-scan", f"OUT={tmp_path / 'out'}", cwd=work, path_dirs=path)
    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert "gitleaks is not installed" in combined
    assert "brew install gitleaks" in combined
    assert "does not pass" in combined


def test_release_scan_fails_closed_without_the_terms_file(
    bare: tuple[Path, list[Path]], tmp_path: Path
) -> None:
    work, path = bare
    fake_gitleaks(path[0])
    result = run_make("release-scan", f"OUT={tmp_path / 'out'}", cwd=work, path_dirs=path)
    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert ".denylist.local" in combined and ".denylist.example" in combined


def test_release_scan_refuses_a_directory_that_is_not_a_repository(
    bare: tuple[Path, list[Path]], tmp_path: Path
) -> None:
    work, path = bare
    fake_gitleaks(path[0])
    (work / ".denylist.local").write_text("placeholder-term-for-test\n", encoding="utf-8")
    out = tmp_path / "plain"
    out.mkdir()
    result = run_make("release-scan", f"OUT={out}", cwd=work, path_dirs=path)
    assert result.returncode != 0
    assert "not a git repository" in result.stdout + result.stderr


def test_release_fails_before_any_check_without_gitleaks(
    bare: tuple[Path, list[Path]], tmp_path: Path
) -> None:
    work, path = bare
    (work / ".denylist.local").write_text("placeholder-term-for-test\n", encoding="utf-8")
    result = run_make(
        "release",
        f"OUT={tmp_path / 'out'}",
        "NAME=Example Name",
        "EMAIL=1+x@users.noreply.github.com",
        cwd=work,
        path_dirs=path,
    )
    assert result.returncode != 0
    assert "gitleaks is not installed" in result.stdout + result.stderr
    assert not (tmp_path / "out").exists()


def test_release_needs_its_arguments(bare: tuple[Path, list[Path]]) -> None:
    work, path = bare
    fake_gitleaks(path[0])
    (work / ".denylist.local").write_text("placeholder-term-for-test\n", encoding="utf-8")
    result = run_make("release", cwd=work, path_dirs=path)
    assert result.returncode != 0
    assert "usage: make release OUT=" in result.stdout + result.stderr


def test_dry_run_prints_the_expected_commands(bare: tuple[Path, list[Path]], tmp_path: Path) -> None:
    work, path = bare
    fake_gitleaks(path[0])
    (work / ".denylist.local").write_text("placeholder-term-for-test\n", encoding="utf-8")
    result = run_make("-n", "release-scan", f"OUT={tmp_path / 'out'}", cwd=work, path_dirs=path)
    assert result.returncode == 0
    assert result.stdout.count("gitleaks") >= 3
    assert "git push" not in result.stdout
