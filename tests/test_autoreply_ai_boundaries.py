"""Tier 3 reaches exactly one write function and no model SDK (AUTO-10, AUTO-11)."""

import ast
from pathlib import Path
from typing import Any

import pytest

from feedhelm_mcp.autoreply.ai.command import CommandDrafter
from feedhelm_mcp.autoreply.ai.fake import ScriptedDrafter
from feedhelm_mcp.autoreply.ai.port import DraftRequest, ReplyDrafter, ReplySender
from tests.fakes.setup_fakes import FakeCommandRunner

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "feedhelm_mcp"
AI = SRC / "autoreply" / "ai"

BANNED_PREFIXES = (
    "feedhelm_mcp.tools",
    "feedhelm_mcp.publish",
    "feedhelm_mcp.safety.facade",
    "feedhelm_mcp.graph.client",
    "feedhelm_mcp.engage.dm",
    "feedhelm_mcp.services.comment_reply",
    "feedhelm_mcp.scheduling",
)
BANNED_ROOTS = frozenset(
    {"subprocess", "socket", "ssl", "http", "urllib", "httpx", "requests", "aiohttp", "anthropic", "openai"}
)
SDK_NAMES = ("anthropic", "openai", "langchain", "litellm", "google.generativeai", "cohere", "mistralai")
BANNED_CALLS = frozenset({"post", "delete", "hide", "publish", "send_dm", "schedule", "set_comment_hidden"})
BANNED_ATTRIBUTES = BANNED_CALLS | {"delete_comment", "writer"}


def ai_files() -> list[Path]:
    return sorted(AI.rglob("*.py"))


def imports(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append(node.module)
            found += [f"{node.module}.{a.name}" for a in node.names]
    return found


def banned_imports(source: str) -> list[str]:
    return [m for m in imports(source) if m.startswith(BANNED_PREFIXES) or m.split(".")[0] in BANNED_ROOTS]


def banned_calls(source: str) -> list[str]:
    hits = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            target = node.func
            name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
            if name in BANNED_CALLS:
                hits.append(name)
    return hits


def test_the_ai_package_has_files() -> None:
    assert {p.name for p in ai_files()} >= {"port.py", "harness.py", "command.py", "fake.py"}


def test_no_ai_module_imports_a_writer_a_network_module_or_a_process_module() -> None:
    offenders = {
        p.relative_to(ROOT).as_posix(): v
        for p in ai_files()
        if (v := banned_imports(p.read_text(encoding="utf-8")))
    }
    assert offenders == {}


def test_no_ai_module_calls_a_write_verb() -> None:
    offenders = {
        p.relative_to(ROOT).as_posix(): v
        for p in ai_files()
        if (v := banned_calls(p.read_text(encoding="utf-8")))
    }
    assert offenders == {}


def test_no_model_sdk_is_named_anywhere_in_the_source_tree() -> None:
    offenders = []
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8").casefold()
        if any(name in text for name in SDK_NAMES):
            offenders.append(path.relative_to(ROOT).as_posix())
    assert offenders == []


def test_the_detectors_catch_planted_offenders() -> None:
    assert banned_imports("import anthropic") == ["anthropic"]
    assert banned_imports("from feedhelm_mcp.tools.writes import x") != []
    assert banned_imports("from feedhelm_mcp.safety.facade import GraphWriter") != []
    assert banned_imports("import subprocess") == ["subprocess"]
    assert banned_imports("from feedhelm_mcp.autoreply.rules import fold") == []
    assert banned_calls("writer.post(a)") == ["post"]
    assert banned_calls("obj.delete(a)") == ["delete"]
    assert banned_calls("print(1)") == []


def test_the_sender_protocol_has_exactly_one_public_method() -> None:
    public = [name for name in vars(ReplySender) if not name.startswith("_")]
    assert public == ["send_reply"]
    assert [n for n in vars(ReplyDrafter) if not n.startswith("_")] == ["draft"]


class StubSender:
    """What the Tier 3 pass gets as its only write capability."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def send_reply(self, comment_id: str, text: str) -> str:
        self.sent.append((comment_id, text))
        return "1"


def reachable_names(obj: Any, depth: int = 3, seen: set[int] | None = None) -> set[str]:
    seen = set() if seen is None else seen
    if id(obj) in seen or depth < 0:
        return set()
    seen.add(id(obj))
    names: set[str] = set()
    for name in dir(obj):
        if name.startswith("__"):
            continue
        names.add(name)
        child = getattr(obj, name, None)
        if callable(child) and not hasattr(child, "__dict__"):
            continue
        if isinstance(child, str | int | float | bytes | type(None)):
            continue
        names |= reachable_names(child, depth - 1, seen)
    return names


def tier3_inputs() -> list[object]:
    request = DraftRequest.build("hello", "warm", 120)
    return [
        StubSender(),
        ScriptedDrafter(["hi"]),
        CommandDrafter(FakeCommandRunner(), ("/opt/x/draft",)),
        request,
    ]


@pytest.mark.parametrize("index", range(4))
def test_nothing_reachable_from_the_tier3_inputs_exposes_a_write_verb(index: int) -> None:
    obj = tier3_inputs()[index]
    assert reachable_names(obj) & BANNED_ATTRIBUTES == set()


def test_the_reachability_walk_would_notice_a_leaky_object() -> None:
    class Leaky:
        def __init__(self) -> None:
            self.inner = type("Inner", (), {"delete": lambda self: None})()

    assert "delete" in reachable_names(Leaky())
