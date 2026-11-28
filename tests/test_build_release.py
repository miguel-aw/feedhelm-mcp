"""scripts/build_release.py on temp git repos: fresh sanitized history, noreply identity, no push."""

import importlib.util
import os
import re
import stat
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "build_release.py"
NOREPLY = "12345+release-bot" + "@" + "users.noreply.github" + ".com"
PERSONAL = "someone" + "@" + "corp-test" + ".invalid"
NAME = "Release Bot"
DATE = "2026-11-20T15:30:00+00:00"
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "PATH": os.environ["PATH"],
    "TZ": "America/Sao_Paulo",
}
FILES = {
    "README.md": "readme\n",
    "LICENSE": "mit\n",
    "pyproject.toml": '[project]\nname = "demo"\nversion = "1.2.3"\n',
    ".gitignore": ".denylist.local\ntemp/\n",
    "src/pkg/__init__.py": "",
    "scripts/run.sh": "#!/bin/sh\n",
    ".githooks/pre-commit": "#!/bin/sh\n",
    ".planning/STATE.md": "private\n",
    ".claude/settings.json": "{}\n",
    "BRIEF.md": "private\n",
    "CLAUDE.md": "private\n",
    "temp/a.txt": "scratch\n",
    "dist/x.whl": "build\n",
    "sub/.DS_Store": "junk\n",
}
REQUIRED = ("README.md", "LICENSE", "pyproject.toml", ".gitignore", "src/pkg/__init__.py")
DENIED = (".planning/STATE.md", ".claude/settings.json", "BRIEF.md", "CLAUDE.md", "temp/a.txt", "dist/x.whl")


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_release_script", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=GIT_ENV
    )
    return done.stdout


def make_dev(tmp_path: Path) -> Path:
    dev = tmp_path / "dev"
    dev.mkdir()
    git(dev, "init", "-q", "-b", "main")
    for rel, text in FILES.items():
        path = dev / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    (dev / "scripts/run.sh").chmod(0o755)
    (dev / ".githooks/pre-commit").chmod(0o755)
    git(dev, "add", "-f", "-A")
    git(dev, "-c", "user.name=Dev", "-c", f"user.email={PERSONAL}", "commit", "-q", "-m", "dev history")
    (dev / ".denylist.local").write_text("private-term\n")  # untracked and ignored
    return dev


def tracked(repo: Path) -> list[str]:
    return git(repo, "ls-files").split()


def test_release_paths_filters_denied_entries_and_nested_junk() -> None:
    module = load()
    paths = [*FILES, ".denylist.local", "a/b/.DS_Store", "graphify-out/x"]
    kept = module.release_paths(paths, REQUIRED)
    assert set(kept) == {
        "README.md",
        "LICENSE",
        "pyproject.toml",
        ".gitignore",
        "src/pkg/__init__.py",
        "scripts/run.sh",
        ".githooks/pre-commit",
    }


def test_release_paths_names_the_first_missing_required_file() -> None:
    module = load()
    with pytest.raises(module.ReleaseError, match=r"required file missing: LICENSE"):
        module.release_paths(["README.md"], ("README.md", "LICENSE"))


def test_commit_env_is_utc_and_ignores_global_git_config() -> None:
    env = load().commit_env("2026-11-20T15:30:00+0000")
    assert env["GIT_AUTHOR_DATE"] == env["GIT_COMMITTER_DATE"] == "2026-11-20T15:30:00+0000"
    assert env["TZ"] == "UTC"
    assert env["GIT_CONFIG_GLOBAL"] == env["GIT_CONFIG_SYSTEM"] == "/dev/null"
    assert "PATH" in env


def test_manifest_diff_is_path_lists() -> None:
    assert load().manifest_diff(["a", "b"], ["b", "c"]) == (["c"], ["a"])


def test_init_builds_one_sanitized_noreply_commit(tmp_path: Path) -> None:
    module = load()
    dev, out = make_dev(tmp_path), tmp_path / "release"
    summary = module.init_release(dev, out, NAME, NOREPLY, DATE, None, REQUIRED)
    files = tracked(out)
    assert not [f for f in files if f in DENIED or f.endswith(".DS_Store")]
    assert ".denylist.local" not in files and not (out / ".denylist.local").exists()
    assert set(files) >= set(REQUIRED) | {"scripts/run.sh"}
    assert stat.S_IMODE((out / "scripts/run.sh").stat().st_mode) & 0o111
    assert stat.S_IMODE((out / ".githooks/pre-commit").stat().st_mode) & 0o111
    assert not stat.S_IMODE((out / "README.md").stat().st_mode) & 0o111
    assert git(out, "rev-list", "--count", "HEAD").strip() == "1"
    fields = git(out, "log", "-1", "--format=%an|%ae|%cn|%ce|%ad|%cd|%s", "--date=raw").strip()
    an, ae, cn, ce, ad, cd, subject = fields.split("|")
    assert (an, ae, cn, ce) == (NAME, NOREPLY, NAME, NOREPLY)
    epoch = str(int(datetime(2026, 11, 20, 15, 30, tzinfo=UTC).timestamp()))
    assert ad == cd == f"{epoch} +0000"
    assert subject == "Initial public release 1.2.3"
    assert PERSONAL not in git(out, "log", "-p", "--all", "--format=fuller")
    assert summary.files == len(files) and summary.commits == 1


def test_init_copies_committed_bytes_not_working_tree_edits(tmp_path: Path) -> None:
    module = load()
    dev = make_dev(tmp_path)
    git(dev, "update-index", "--assume-unchanged", "README.md")
    (dev / "README.md").write_text("edited after commit\n")
    out = tmp_path / "release"
    module.init_release(dev, out, NAME, NOREPLY, DATE, None, REQUIRED)
    assert (out / "README.md").read_text() == "readme\n"


@pytest.mark.parametrize(
    "email", [PERSONAL, "x" + "@" + "users.noreply.github" + ".com.evil.test", "", "noreply"]
)
def test_init_refuses_a_non_noreply_email(tmp_path: Path, email: str) -> None:
    module = load()
    dev = make_dev(tmp_path)
    with pytest.raises(module.ReleaseError):
        module.init_release(dev, tmp_path / "release", NAME, email, DATE, None, REQUIRED)
    assert not (tmp_path / "release").exists()


def test_init_refuses_a_dirty_dev_tree(tmp_path: Path) -> None:
    module = load()
    dev = make_dev(tmp_path)
    (dev / "README.md").write_text("dirty\n")
    with pytest.raises(module.ReleaseError, match="dirty"):
        module.init_release(dev, tmp_path / "release", NAME, NOREPLY, DATE, None, REQUIRED)


def test_init_refuses_an_output_inside_the_dev_repo(tmp_path: Path) -> None:
    module = load()
    dev = make_dev(tmp_path)
    with pytest.raises(module.ReleaseError, match="outside"):
        module.init_release(dev, dev / "temp" / "release", NAME, NOREPLY, DATE, None, REQUIRED)


def test_init_refuses_a_non_empty_output(tmp_path: Path) -> None:
    module = load()
    dev, out = make_dev(tmp_path), tmp_path / "release"
    out.mkdir()
    (out / "keep.txt").write_text("x")
    with pytest.raises(module.ReleaseError, match="empty"):
        module.init_release(dev, out, NAME, NOREPLY, DATE, None, REQUIRED)
    assert (out / "keep.txt").exists()


def test_init_refuses_when_a_required_file_is_missing(tmp_path: Path) -> None:
    module = load()
    dev = make_dev(tmp_path)
    with pytest.raises(module.ReleaseError, match=r"required file missing: SECURITY\.md"):
        module.init_release(dev, tmp_path / "release", NAME, NOREPLY, DATE, None, (*REQUIRED, "SECURITY.md"))
    assert not (tmp_path / "release").exists()


def test_update_adds_exactly_one_commit_and_replaces_the_tree(tmp_path: Path) -> None:
    module = load()
    dev, out = make_dev(tmp_path), tmp_path / "release"
    module.init_release(dev, out, NAME, NOREPLY, DATE, None, REQUIRED)
    (dev / "README.md").write_text("second\n")
    git(dev, "rm", "-q", "-f", "LICENSE")
    (dev / "NEW.txt").write_text("new\n")
    (dev / "LICENSE").write_text("mit again\n")
    git(dev, "add", "-A")
    git(dev, "-c", "user.name=Dev", "-c", f"user.email={PERSONAL}", "commit", "-q", "-m", "more")
    (dev / "scripts/run.sh").unlink()
    git(dev, "add", "-A")
    git(dev, "-c", "user.name=Dev", "-c", f"user.email={PERSONAL}", "commit", "-q", "-m", "drop script")
    summary = module.update_release(dev, out, NAME, NOREPLY, "2026-11-21T10:00:00+00:00", None, REQUIRED)
    assert git(out, "rev-list", "--count", "HEAD").strip() == "2"
    assert (out / "README.md").read_text() == "second\n"
    assert (out / "NEW.txt").exists() and not (out / "scripts/run.sh").exists()
    assert git(out, "log", "-1", "--format=%s").strip() == "Release 1.2.3"
    assert summary.added == ["NEW.txt"] and summary.removed == ["scripts/run.sh"]
    assert git(out, "status", "--porcelain").strip() == ""
    assert PERSONAL not in git(out, "log", "--all", "--format=fuller")


def test_update_refuses_a_dirty_clone_a_clone_inside_dev_and_no_changes(tmp_path: Path) -> None:
    module = load()
    dev, out = make_dev(tmp_path), tmp_path / "release"
    module.init_release(dev, out, NAME, NOREPLY, DATE, None, REQUIRED)
    with pytest.raises(module.ReleaseError, match="no changes"):
        module.update_release(dev, out, NAME, NOREPLY, DATE, None, REQUIRED)
    (out / "README.md").write_text("local edit\n")
    with pytest.raises(module.ReleaseError, match="dirty"):
        module.update_release(dev, out, NAME, NOREPLY, DATE, None, REQUIRED)
    with pytest.raises(module.ReleaseError, match="outside"):
        module.update_release(dev, dev, NAME, NOREPLY, DATE, None, REQUIRED)


def test_cli_exit_codes_and_output_hold_counts_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load()
    dev, out = make_dev(tmp_path), tmp_path / "release"
    argv = ["init", "--out", str(out), "--name", NAME, "--email", NOREPLY, "--date", DATE]
    code = module.main([*argv, "--source", str(dev)], required=REQUIRED)
    text = capsys.readouterr().out
    assert code == 0 and "1 commit" in text
    assert "private-term" not in text and PERSONAL not in text
    bad = module.main(
        ["init", "--out", str(tmp_path / "r2"), "--name", NAME, "--email", PERSONAL, "--source", str(dev)],
        required=REQUIRED,
    )
    assert bad == 1
    assert PERSONAL not in capsys.readouterr().err


def test_script_has_no_push_remote_or_publish_capability() -> None:
    source = SCRIPT.read_text()
    assert not re.search(r"""["'](push|remote|gh|publish|twine|clone)["']""", source)
    assert "shell=True" not in source
