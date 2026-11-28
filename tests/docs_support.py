"""Pure markdown helpers shared by the documentation tests (parity, links, personal data)."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ALLOWED_HOSTS = frozenset(
    {
        "developers.facebook.com",
        "help.instagram.com",
        "www.facebook.com",
        "business.facebook.com",
        "www.meta.com",
        "transparency.meta.com",
        "docs.astral.sh",
        "github.com",
        "docs.github.com",
        "pypi.org",
        "test.pypi.org",
        "modelcontextprotocol.io",
        "docs.anthropic.com",
        "code.claude.com",
        "claude.ai",
        "www.contributor-covenant.org",
        "keepachangelog.com",
        "semver.org",
        "opensource.org",
    }
)
HOME_PLACEHOLDERS = frozenset({"you", "user", "username", "name", "example", "absolute"})
EMAIL_OK_DOMAINS = frozenset({"example.com", "example.org", "users.noreply.github.com"})

_FENCE = re.compile(r"^```([^\n`]*)\n(.*?)^```[ \t]*$", re.DOTALL | re.MULTILINE)
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
_LINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_HOME = re.compile(r"/(?:Users|home)/([A-Za-z0-9._-]+)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})")
_HANDLE = re.compile(r"(?<![\w@/.])@([A-Za-z0-9_.]{3,})")
_LONG_ID = re.compile(r"(?<!\d)\d{15,}(?!\d)")
_SLUG_DROP = re.compile(r"[^\w\- ]", re.UNICODE)


def strip_fences(text: str) -> str:
    """Return the text with fenced code blocks blanked (line count preserved)."""
    return _FENCE.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def github_slug(heading: str) -> str:
    cleaned = _SLUG_DROP.sub("", heading.lower().replace("`", ""))
    return cleaned.replace(" ", "-")


def headings(text: str, level: int = 2) -> list[str]:
    body = strip_fences(text)
    return [m.group(2) for m in _HEADING.finditer(body) if len(m.group(1)) == level]


def anchors(text: str) -> set[str]:
    """All GitHub anchors of a document, with -1, -2 for duplicates."""
    seen: dict[str, int] = {}
    out: set[str] = set()
    for m in _HEADING.finditer(strip_fences(text)):
        slug = github_slug(m.group(2))
        count = seen.get(slug, 0)
        out.add(slug if count == 0 else f"{slug}-{count}")
        seen[slug] = count + 1
    return out


def links(text: str) -> list[tuple[str, str]]:
    """Inline link targets as (path_or_url, anchor); code fences and inline code ignored."""
    body = _INLINE_CODE.sub("", strip_fences(text))
    out: list[tuple[str, str]] = []
    for m in _LINK.finditer(body):
        target = m.group(1).strip("<>")
        path, _, anchor = target.partition("#")
        out.append((path, anchor))
    return out


def fences(text: str) -> list[tuple[str, str]]:
    return [(m.group(1).strip(), m.group(2)) for m in _FENCE.finditer(text)]


def comparable_fence(body: str) -> str:
    keep = [ln for ln in body.splitlines() if not ln.lstrip().startswith(("#", "//"))]
    return "\n".join(keep).strip()


def personal_problems(text: str) -> list[str]:
    problems: list[str] = []
    if any(m.group(1).lower() not in HOME_PLACEHOLDERS for m in _HOME.finditer(text)):
        problems.append("home-path")
    if any(m.group(1).lower() not in EMAIL_OK_DOMAINS for m in _EMAIL.finditer(text)):
        problems.append("email")
    if _LONG_ID.search(text):
        problems.append("long-id")
    prose = _INLINE_CODE.sub("", strip_fences(text))
    prose = _EMAIL.sub("", prose)
    if any(m.group(1).lower() not in HOME_PLACEHOLDERS for m in _HANDLE.finditer(prose)):
        problems.append("handle")
    return problems


def tracked(root: Path = ROOT) -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True).stdout
    return [ln for ln in out.splitlines() if ln and (root / ln).is_file()]


def published_docs(root: Path = ROOT) -> list[Path]:
    result: list[Path] = []
    for rel in tracked(root):
        parts = rel.split("/")
        if len(parts) == 1 and rel.endswith(".md") and rel != "CLAUDE.md":
            result.append(root / rel)
        elif parts[0] == "docs" and rel.endswith(".md"):
            result.append(root / rel)
        elif parts[0] == ".github" and rel.endswith((".md", ".yml", ".yaml")):
            result.append(root / rel)
    return sorted(result)


def pairs(files: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """Pair docs/en/X with docs/pt-BR/X (and READMEs). Returns (pairs, orphans)."""
    names = set(files)
    found: list[tuple[str, str]] = []
    orphans: list[str] = []
    for rel in sorted(names):
        if rel.startswith("docs/en/"):
            other = "docs/pt-BR/" + rel[len("docs/en/") :]
            (found.append((rel, other)) if other in names else orphans.append(rel))
        elif rel.startswith("docs/pt-BR/"):
            other = "docs/en/" + rel[len("docs/pt-BR/") :]
            if other not in names:
                orphans.append(rel)
    if "README.pt-BR.md" in names and "README.md" in names:
        found.append(("README.md", "README.pt-BR.md"))
    elif "README.pt-BR.md" in names:
        orphans.append("README.pt-BR.md")
    return found, orphans


def map_target(target: str) -> str:
    """Map an English link target to its pt-BR counterpart."""
    return target.replace("docs/en/", "docs/pt-BR/").replace("README.md", "README.pt-BR.md")
