"""Build the public release tree with a FRESH, sanitized git history (dev-only, not packaged).

Usage:
  build_release.py init   --out DIR  --name NAME --email NOREPLY [--date ISO] [--message TEXT]
  build_release.py update --repo DIR --name NAME --email NOREPLY [--date ISO] [--message TEXT]
  (both take --source DIR, default: this repository)

`init` writes a brand-new single-commit repository; `update` replaces the tree of an existing
clone and adds exactly one commit. Files come from `git show HEAD:<path>` of tracked files only,
so the result is a commit and never a dirty working tree. Planning notes, private briefs, local
denylists and tool settings are never copied. Commits use the given noreply identity, UTC dates
and a clean git environment. This script only writes a local directory: it has no network,
remote, upload or publishing capability. Stdlib only; every subprocess uses an argument list.
Exit 0 on success, 1 when a safety rule refuses the build.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DENY_PREFIXES = (".planning/", ".claude/", "temp/", "dist/", "build/", "graphify-out/")
DENY_NAMES = frozenset({"BRIEF.md", "CLAUDE.md", ".denylist.local", ".DS_Store"})
REQUIRED = (
    "README.md",
    "README.pt-BR.md",
    "LICENSE",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "CHANGELOG.md",
    "pyproject.toml",
    "uv.lock",
    ".gitignore",
    "src/feedhelm_mcp/__init__.py",
)
NOREPLY_RE = re.compile(r"^[A-Za-z0-9._+-]+@users\.noreply\.github\.com$")
EXEC_MODE = "100755"
FILE_MODES = frozenset({"100644", EXEC_MODE})


class ReleaseError(Exception):
    """A safety rule refused the build; the message names the rule, never file content."""


@dataclass
class Summary:
    files: int
    commits: int
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


def release_paths(tracked: Sequence[str], required: Sequence[str] = REQUIRED) -> list[str]:
    """Pure: tracked paths minus the denied ones; raises when a required file would be absent."""
    kept = [p for p in tracked if not p.startswith(DENY_PREFIXES) and p.rsplit("/", 1)[-1] not in DENY_NAMES]
    for name in required:
        if name not in kept:
            raise ReleaseError(f"required file missing: {name}")
    return kept


def commit_env(date_utc: str) -> dict[str, str]:
    """Clean environment: dates in UTC, no global or system git config (so no personal identity)."""
    return {
        "GIT_AUTHOR_DATE": date_utc,
        "GIT_COMMITTER_DATE": date_utc,
        "TZ": "UTC",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "PATH": os.environ.get("PATH", ""),
    }


def manifest_diff(old: Sequence[str], new: Sequence[str]) -> tuple[list[str], list[str]]:
    """Pure: (added, removed) path lists."""
    before, after = set(old), set(new)
    return sorted(after - before), sorted(before - after)


def _git(repo: Path, *args: str, env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False, env=env)
    if done.returncode != 0:
        raise ReleaseError(f"git {args[0]} failed")
    return done


def _normalise_date(raw: str | None) -> str:
    moment = datetime.now(UTC) if raw is None else datetime.fromisoformat(raw)
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S+0000")


def _check_email(email: str) -> None:
    if not NOREPLY_RE.match(email):
        raise ReleaseError("the release email must be a users.noreply.github.com address")


def _inside(child: Path, parent: Path) -> bool:
    child, parent = child.resolve(), parent.resolve()
    return child == parent or parent in child.parents


def _check_source(source: Path, env: dict[str, str]) -> None:
    _git(source, "rev-parse", "--verify", "HEAD", env=env)
    if _git(source, "status", "--porcelain", env=env).stdout.strip():
        raise ReleaseError("the dev worktree is dirty; commit or discard changes first")


def _tracked_entries(source: Path, env: dict[str, str]) -> dict[str, str]:
    raw = _git(source, "ls-files", "-s", "-z", env=env).stdout
    entries: dict[str, str] = {}
    for item in raw.split(b"\0"):
        if not item:
            continue
        meta, _, path = item.decode().partition("\t")
        mode = meta.split()[0]
        if mode not in FILE_MODES:
            raise ReleaseError("a tracked symlink or submodule cannot be released")
        entries[path] = mode
    return entries


def _write_tree(
    source: Path, dest: Path, paths: Sequence[str], modes: dict[str, str], env: dict[str, str]
) -> None:
    for rel in paths:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_git(source, "show", f"HEAD:{rel}", env=env).stdout)
        target.chmod(0o755 if modes[rel] == EXEC_MODE else 0o644)


def _default_message(dest: Path, prefix: str) -> str:
    version = tomllib.loads((dest / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    return f"{prefix} {version}"


def _commit(dest: Path, name: str, email: str, date: str, message: str) -> None:
    env = commit_env(date)
    _git(dest, "add", "-A", env=env)
    _git(
        dest,
        "-c",
        f"user.name={name}",
        "-c",
        f"user.email={email}",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--no-verify",
        "-q",
        "-m",
        message,
        env=env,
    )


def _plan(source: Path, required: Sequence[str], env: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    _check_source(source, env)
    modes = _tracked_entries(source, env)
    return release_paths(sorted(modes), required), modes


def init_release(
    source: Path,
    out: Path,
    name: str,
    email: str,
    date: str | None,
    message: str | None,
    required: Sequence[str] = REQUIRED,
) -> Summary:
    _check_email(email)
    env = commit_env(_normalise_date(date))
    if _inside(out, source) or _inside(source, out):
        raise ReleaseError("the output directory must be outside the dev repository")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ReleaseError("the output directory must be empty")
    paths, modes = _plan(source, required, env)
    out.mkdir(parents=True, exist_ok=True)
    _git(out, "init", "-q", "-b", "main", env=env)
    _write_tree(source, out, paths, modes, env)
    text = message or _default_message(out, "Initial public release")
    _commit(out, name, email, env["GIT_AUTHOR_DATE"], text)
    return Summary(len(paths), 1, added=sorted(paths))


def update_release(
    source: Path,
    repo: Path,
    name: str,
    email: str,
    date: str | None,
    message: str | None,
    required: Sequence[str] = REQUIRED,
) -> Summary:
    _check_email(email)
    env = commit_env(_normalise_date(date))
    if _inside(repo, source) or _inside(source, repo):
        raise ReleaseError("the release clone must be outside the dev repository")
    if _git(repo, "status", "--porcelain", env=env).stdout.strip():
        raise ReleaseError("the release clone is dirty; commit or discard its changes first")
    paths, modes = _plan(source, required, env)
    old = _git(repo, "ls-files", "-z", env=env).stdout.decode().split("\0")
    old = [p for p in old if p]
    for rel in old:
        (repo / rel).unlink(missing_ok=True)
    for directory in sorted({str(Path(p).parent) for p in old if "/" in p}, key=len, reverse=True):
        with contextlib.suppress(OSError):  # only empty directories go
            (repo / directory).rmdir()
    _write_tree(source, repo, paths, modes, env)
    _git(repo, "add", "-A", env=env)
    if not _git(repo, "status", "--porcelain", env=env).stdout.strip():
        raise ReleaseError("no changes since the last release commit")
    text = message or _default_message(repo, "Release")
    _commit(repo, name, email, env["GIT_AUTHOR_DATE"], text)
    commits = int(_git(repo, "rev-list", "--count", "HEAD", env=env).stdout.decode().strip())
    added, removed = manifest_diff(old, paths)
    return Summary(len(paths), commits, added=added, removed=removed)


def _parse(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="build_release.py", description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode, flag in (("init", "--out"), ("update", "--repo")):
        p = sub.add_parser(mode)
        p.add_argument(flag, required=True, type=Path, dest="target")
        p.add_argument("--name", required=True)
        p.add_argument("--email", required=True)
        p.add_argument("--date")
        p.add_argument("--message")
        p.add_argument("--source", type=Path, default=ROOT)
    return parser.parse_args(list(argv))


def main(argv: Sequence[str] | None = None, required: Sequence[str] = REQUIRED) -> int:
    try:
        opts = _parse(sys.argv[1:] if argv is None else argv)
    except SystemExit as exit_:
        return int(exit_.code or 2)
    action = init_release if opts.mode == "init" else update_release
    try:
        summary = action(
            opts.source.resolve(),
            opts.target.resolve(),
            opts.name,
            opts.email,
            opts.date,
            opts.message,
            required,
        )
    except (ReleaseError, ValueError, OSError) as err:
        sys.stderr.write(f"build_release: refused: {err}\n")
        return 1
    sys.stdout.write(f"build_release: {summary.files} files, {summary.commits} commit(s) in {opts.target}\n")
    for path in summary.added:
        sys.stdout.write(f"+ {path}\n")
    for path in summary.removed:
        sys.stdout.write(f"- {path}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
