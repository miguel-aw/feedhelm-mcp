"""Working-tree secret and personal-data scan (dev-only, not packaged).

Usage: python scripts/denylist_scan.py [--terms FILE] [--files | --history] [ROOT]
  --terms FILE   private terms from FILE (outside ROOT) instead of ROOT/.denylist.local
  --files        scan every regular file of a plain directory (e.g. an extracted sdist)
  --history      scan every commit of the git repo ROOT: diffs, messages, author/committer identities
Exit 0 clean, 1 hits, 2 usage/git error. Output is ``path:line: RULE`` only; the
matched text is never printed, so the scan cannot leak what it finds.

Two layers: generic patterns committed here, plus private terms in the git-ignored
``.denylist.local`` (one term per line, ``#`` comments). The local file is optional.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

LOCAL_FILE = ".denylist.local"
MIN_TERM_LEN = 4
BINARY_SNIFF_BYTES = 8192
HOME_PLACEHOLDERS = frozenset({"example", "runner", "user", "username", "me", "you", "name"})
EMAIL_DOMAINS = frozenset({"example.com", "example.org", "example.net", "users.noreply.github.com"})

# Pattern text is split so this file never contains a literal match of its own rules.
_PEM = "-" * 5 + "BEGIN [A-Z ]*PRIV" + "ATE KEY" + "-" * 5

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("meta_token", re.compile(r"EAA[A-Za-z0-9]{20,}")),
    ("bearer_token", re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]{20,}")),
    (
        "token_param",
        re.compile(r"(?i)(access_token|client_secret|app_secret|input_token)=[A-Za-z0-9._~+/-]{16,}"),
    ),
    ("app_secret_pair", re.compile(r"\b\d{15,16}\|[A-Za-z0-9_-]{20,}")),
    ("aws_key_id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key", re.compile(_PEM)),
)
HOME_RE = re.compile(r"/(?:Users|home)/([A-Za-z0-9._-]+)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})")


def list_files(root: Path) -> list[Path]:
    """Tracked plus untracked-not-ignored files, relative to ``root``."""
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-co", "--exclude-standard", "-z"],
        capture_output=True,
        check=True,
    ).stdout
    return [Path(p.decode()) for p in out.split(b"\0") if p]


def list_plain_files(root: Path) -> list[Path]:
    """Every regular file under ``root`` (dotfiles included), relative; symlinks are not followed."""
    found: list[Path] = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            found.append(path.relative_to(root))
    return found


def load_local_terms(root: Path, path: Path | None = None) -> list[str]:
    path = path if path is not None else root / LOCAL_FILE
    if not path.is_file():
        return []
    terms: list[str] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        term = raw.strip()
        if not term or term.startswith("#"):
            continue
        if len(term) < MIN_TERM_LEN:
            sys.stderr.write(f"{LOCAL_FILE}: ignoring a term shorter than {MIN_TERM_LEN} chars\n")
            continue
        terms.append(term.lower())
    return terms


def _line_rules(line: str, terms: Sequence[str]) -> list[str]:
    rules = [name for name, rx in PATTERNS if rx.search(line)]
    if any(m.group(1).lower() not in HOME_PLACEHOLDERS for m in HOME_RE.finditer(line)):
        rules.append("home_path")
    if any(m.group(1).lower() not in EMAIL_DOMAINS for m in EMAIL_RE.finditer(line)):
        rules.append("email")
    lowered = line.lower()
    if any(t in lowered for t in terms):
        rules.append("local_term")
    return rules


def scan_text(text: str, terms: Sequence[str]) -> list[tuple[int, str]]:
    """Return (line number, rule name) for every hit."""
    hits: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        hits.extend((number, rule) for rule in _line_rules(line, terms))
    return hits


def _is_tracked(root: Path, name: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--error-unmatch", name],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


COMMIT_MARK = "\0COMMIT "
LOG_FORMAT = "--format=%x00COMMIT %H%n%an <%ae>%n%cn <%ce>%n%B"


def _without_diff_prefix(body: str) -> str:
    """Drop the one-character diff marker ('+', '-', ' ') of every line after the first diff header.

    Without this, an added decorator line looks like a mailbox name followed by a domain to the
    email rule. Line numbers are unchanged; commit identities and messages come before the diff.
    """
    out: list[str] = []
    in_diff = False
    for line in body.splitlines():
        if line.startswith("diff --git "):
            in_diff = True
        elif in_diff and line[:1] in ("+", "-", " "):
            line = line[1:]
        out.append(line)
    return "\n".join(out)


def scan_history(root: Path, terms: Sequence[str]) -> tuple[int, int]:
    """Scan every commit of ``root``. Output is ``commit:<short sha>:<line>: RULE`` only."""
    out = subprocess.run(
        ["git", "-C", str(root), "log", "--all", "-p", "--no-color", "--no-ext-diff", LOG_FORMAT],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8", errors="replace")
    chunks = [c for c in out.split(COMMIT_MARK) if c.strip()]
    total = 0
    for chunk in chunks:
        sha, _, body = chunk.partition("\n")
        for number, rule in scan_text(_without_diff_prefix(body), terms):
            sys.stdout.write(f"commit:{sha.strip()[:7]}:{number}: {rule}\n")
            total += 1
    return total, len(chunks)


def _scan_files(root: Path, files: Sequence[Path], terms: Sequence[str], skip: set[str]) -> int:
    total = 0
    for rel in files:
        if rel.name in skip:
            continue
        try:
            data = (root / rel).read_bytes()
        except OSError:
            continue
        if b"\0" in data[:BINARY_SNIFF_BYTES]:
            continue
        for number, rule in scan_text(data.decode("utf-8", errors="replace"), terms):
            sys.stdout.write(f"{rel}:{number}: {rule}\n")
            total += 1
    return total


class _Usage(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        sys.stderr.write("usage: denylist_scan.py [--terms FILE] [--files | --history] [ROOT]\n")
        raise SystemExit(2)


def _parse(args: Sequence[str]) -> argparse.Namespace:
    parser = _Usage(add_help=False)
    parser.add_argument("--terms", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--files", action="store_true")
    mode.add_argument("--history", action="store_true")
    parser.add_argument("root", nargs="?", default=".")
    return parser.parse_args(list(args))


def main(argv: Sequence[str] | None = None) -> int:
    try:
        opts = _parse(sys.argv[1:] if argv is None else argv)
    except SystemExit as exit_:
        return int(exit_.code or 2)
    root = Path(opts.root).resolve()
    if opts.terms is not None and not opts.terms.is_file():
        sys.stderr.write("denylist_scan: the --terms file was not found\n")
        return 2
    terms_path = opts.terms if opts.terms is not None else root / LOCAL_FILE
    if opts.terms is None and not terms_path.is_file():
        sys.stderr.write(
            f"notice: {LOCAL_FILE} not found; only generic patterns checked (see .denylist.example)\n"
        )
    terms = load_local_terms(root, terms_path)

    if opts.history:
        try:
            total, count = scan_history(root, terms)
        except (subprocess.CalledProcessError, OSError):
            sys.stderr.write("denylist_scan: not a git repository or git unavailable\n")
            return 2
        sys.stdout.write(f"denylist_scan: {total} hit(s) in {count} commit(s)\n")
        return 1 if total else 0

    total = 0
    if opts.files:
        if not root.is_dir():
            sys.stderr.write("denylist_scan: not a directory\n")
            return 2
        files = list_plain_files(root)
        if any(rel.name == LOCAL_FILE for rel in files):
            sys.stdout.write(f"{LOCAL_FILE}:1: denylist_present\n")
            total += 1
    else:
        try:
            files = list_files(root)
        except (subprocess.CalledProcessError, OSError):
            sys.stderr.write("denylist_scan: not a git repository or git unavailable\n")
            return 2
        if _is_tracked(root, LOCAL_FILE):
            sys.stdout.write(f"{LOCAL_FILE}:1: denylist_tracked\n")
            total += 1

    total += _scan_files(root, files, terms, {LOCAL_FILE, ".denylist.example"})
    sys.stdout.write(f"denylist_scan: {total} hit(s) in {len(files)} file(s)\n")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
