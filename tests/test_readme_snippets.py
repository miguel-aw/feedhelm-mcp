"""README lint: client snippets parse, use placeholders only, never the bare-name uvx trap, no secrets."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
README_PT = (ROOT / "README.pt-BR.md").read_text(encoding="utf-8")
READMES = {"README.md": README, "README.pt-BR.md": README_PT}


def _load(*names: str) -> str:
    return "\n".join((ROOT / n).read_text(encoding="utf-8") for n in names)


EN_TEXT = _load("README.md", "docs/en/claude-config.md")
PT_TEXT = _load("README.pt-BR.md", "docs/pt-BR/claude-config.md")
DOCS_TEXT = _load("README.md", "README.pt-BR.md", "docs/en/claude-config.md", "docs/pt-BR/claude-config.md")
FENCE = re.compile(r"^```(\w*)\n(.*?)^```", re.DOTALL | re.MULTILINE)
# uvx immediately followed by the name that belongs to an unrelated PyPI project.
BARE_UVX_START = re.compile(r"uvx\s+feedhelm\b")
SECRET_NAMES = re.compile(r"FEEDHELM_(ACCESS_TOKEN|APP_SECRET)|\bEAA[A-Za-z0-9]{6,}")


def blocks() -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in FENCE.finditer(DOCS_TEXT)]


def launches_server(body: str) -> bool:
    return "uvx" in body or '"command"' in body


def has_bare_uvx(text: str) -> bool:
    for line in text.splitlines():
        if BARE_UVX_START.search(line):
            return True
        if "uvx" in line and "--from" not in line and re.search(r"\bfeedhelm\b", line):
            return True
    return False


def test_there_are_snippets() -> None:
    assert len(blocks()) >= 8


def test_json_blocks_parse() -> None:
    parsed = [json.loads(body) for lang, body in blocks() if lang == "json"]
    assert len(parsed) >= 4  # desktop config and language entry, in both languages


def test_no_bare_uvx_anywhere_in_readme() -> None:
    assert not has_bare_uvx(DOCS_TEXT)


def test_json_args_never_start_with_the_bare_name() -> None:
    for lang, body in blocks():
        if lang != "json":
            continue
        data = json.loads(body)
        for server in data.get("mcpServers", {}).values():
            if server.get("command", "").endswith("uvx"):
                args = server["args"]
                assert args[args.index("--from") + 1] != "feedhelm"
                assert args[args.index("--with") + 1] == "keyring"


def test_bare_uvx_check_catches_planted_lines() -> None:
    assert has_bare_uvx("uvx feedhelm serve")
    assert has_bare_uvx("claude mcp add x -- /p/uvx feedhelm serve")
    assert has_bare_uvx('"args": ["feedhelm"] with uvx feedhelm')
    assert not has_bare_uvx("uvx --from feedhelm-mcp feedhelm serve")


def test_launch_snippets_have_serve_and_from() -> None:
    launching = [body for _, body in blocks() if launches_server(body)]
    assert len(launching) >= 4  # claude code and desktop, in both languages
    for body in launching:
        assert "serve" in body
        assert "--from" in body or '"--from"' in body


def test_snippets_hold_no_secret_and_env_only_language() -> None:
    for lang, body in blocks():
        assert not SECRET_NAMES.search(body)
        if lang == "json":
            for key in _env_keys(json.loads(body)):
                assert key == "FEEDHELM_LANGUAGE"
                assert not re.search(r"token|secret|key", key, re.IGNORECASE)


def _env_keys(data: Any) -> list[str]:
    keys: list[str] = []
    if isinstance(data, dict):
        for name, value in data.items():
            if name == "env" and isinstance(value, dict):
                keys.extend(value)
            keys.extend(_env_keys(value))
    elif isinstance(data, list):
        for item in data:
            keys.extend(_env_keys(item))
    return keys


def test_placeholders_only_no_personal_paths() -> None:
    assert not re.search(r"/Users/(?!<)[A-Za-z0-9_.-]+/", DOCS_TEXT)
    assert not re.search(r"/home/[a-z0-9_.-]+/", DOCS_TEXT)
    assert not re.search(r"C:\\Users\\", DOCS_TEXT)
    assert "ABSOLUTE/PATH/TO/uvx" in EN_TEXT
    assert "CAMINHO/ABSOLUTO/PARA/uvx" in PT_TEXT


def test_both_languages_and_both_clients() -> None:
    assert "Connect to Claude" in EN_TEXT
    assert "Conectar ao Claude" in PT_TEXT
    assert EN_TEXT.count("claude mcp add") >= 1 and PT_TEXT.count("claude mcp add") >= 1
    assert EN_TEXT.count("claude_desktop_config.json") >= 1
    assert PT_TEXT.count("claude_desktop_config.json") >= 1
    assert "--scope user" in EN_TEXT and "--scope user" in PT_TEXT


def test_secrets_warning_present_in_both_languages() -> None:
    assert "Never put your access token or app secret in a Claude config" in EN_TEXT
    assert "Nunca coloque sua chave de acesso" in PT_TEXT


def test_every_registered_tool_is_documented(read_runtime: ReadRuntime) -> None:
    names = [s.name for s in build_read_specs(read_runtime, load_settings(), "0.1.0")]
    assert len(names) == 18
    for name in names:
        for rel, text in READMES.items():
            assert text.count(f"`{name}`") >= 1, f"{rel}: {name}"


@pytest.mark.parametrize("rel", sorted(READMES))
def test_experimental_label_documented(rel: str) -> None:
    assert READMES[rel].count("[EXPERIMENTAL]") >= 8  # eight tools in each language


def _section(title: str, text: str | None = None) -> str:
    body = text if text is not None else (README_PT if title in GUIDED_PT else README)
    start = body.index(f"## {title}\n")
    nxt = body.find("\n## ", start + 1)
    return body[start : nxt if nxt != -1 else len(body)]


GUIDED = {
    "Guided setup": (
        "hidden prompt",
        "The choice is saved",
        "Confirm account",
    ),
    "Configuração guiada": (
        "campo oculto",
        "A escolha fica guardada",
        "Confirmar conta",
    ),
}
GUIDED_PT = {"Configuração guiada"}


@pytest.mark.parametrize("title", list(GUIDED))
def test_guided_setup_section_covers_the_essentials(title: str) -> None:
    text = _section(title)
    assert "feedhelm setup" in text
    assert "feedhelm-connect" in text  # the shipped skill
    assert "docs/bundle/feedhelm-connect-bundle.md" in text
    assert "5258005" in text
    assert "<ig_handle>" in text and "<home>" in text
    for phrase in GUIDED[title]:
        assert phrase in text, phrase
    assert not SECRET_NAMES.search(text)
    assert not has_bare_uvx(text)


def test_guided_setup_never_asks_for_a_secret_on_the_command_line() -> None:
    for title in GUIDED:
        text = _section(title)
        assert "--token" not in text and "--secret" not in text


WRITE_TOOLS = (
    "publish_image",
    "publish_carousel",
    "continue_publish",
    "publish_reel",
    "publish_reel_file",
    "publish_image_file",
    "publish_carousel_file",
    "delete_media",
    "set_comments_enabled",
    "reply_to_comment",
    "set_comment_hidden",
    "delete_comment",
    "send_dm_reply",
)
EXPERIMENTAL_WRITE_TOOLS = (
    "publish_reel",
    "delete_media",
    "set_comments_enabled",
    "send_dm_reply",
)


def test_every_write_tool_is_documented_in_both_languages() -> None:
    import asyncio
    from pathlib import Path

    from tests.fakes.object_store import FakeObjectStore
    from tests.fakes.publish_file_rig import HeadRecorder, make_ports
    from tests.fakes.publish_tool_rig import PublishToolRig

    ports = make_ports(FakeObjectStore(), Path.home(), HeadRecorder())
    rig = PublishToolRig(
        "CANARY-readme", ports, with_undo=True, write_capabilities=["publish", "delete", "comments"]
    )
    base = {s.name for s in asyncio.run(rig.tools())}
    from tests.fakes.engage_tool_rig import EngageToolRig

    base |= {
        s.name
        for s in asyncio.run(
            EngageToolRig("CANARY-readme", write_capabilities=["comments", "messages"]).tools()
        )
    }
    listed = {name for name in base if name in WRITE_TOOLS}
    assert listed == set(WRITE_TOOLS)  # the list above cannot drift from what the server lists
    for name in WRITE_TOOLS:
        for rel, text in READMES.items():
            assert text.count(f"`{name}`") >= 1, f"{rel}: {name}"


def test_experimental_write_tools_carry_the_label_in_each_table_row() -> None:
    for name in EXPERIMENTAL_WRITE_TOOLS:
        for rel, text in READMES.items():
            rows = [line for line in text.splitlines() if line.startswith(f"| `{name}`")]
            assert len(rows) == 1, f"{rel}: {name}"
            assert "[EXPERIMENTAL]" in rows[0], f"{rel}: {name}"


def test_file_publish_tools_verified_live_carry_no_label_in_each_table_row() -> None:
    for name in ("publish_reel_file", "publish_image_file", "publish_carousel_file"):
        for rel, text in READMES.items():
            rows = [line for line in text.splitlines() if line.startswith(f"| `{name}`")]
            assert len(rows) == 1, f"{rel}: {name}"
            assert "[EXPERIMENTAL]" not in rows[0], f"{rel}: {name}"


def test_publishing_notes_in_both_languages() -> None:
    assert "delete and republish" in README and "likes and comments" in README
    assert "apagar e publicar de novo" in README_PT and "curtidas e comentários" in README_PT
    assert "lifecycle rule" in README and "regra de ciclo de vida" in README_PT
    assert README.count("write_capabilities") >= 1 and README_PT.count("write_capabilities") >= 1


def test_comment_editing_is_documented_as_impossible_in_both_languages() -> None:
    assert "cannot be edited" in README
    assert "não podem ser editados" in README_PT


def test_every_tool_of_a_full_server_is_documented_twice() -> None:
    import asyncio

    from tests.fakes.engage_tool_rig import EngageToolRig

    rig = EngageToolRig(
        "CANARY-readme", write_capabilities=["publish", "comments", "messages", "delete", "collaboration"]
    )
    names = {tool.name for tool in asyncio.run(rig.tools())}
    assert {"list_conversations", "read_conversation"} <= names
    for name in names:
        for rel, text in READMES.items():
            assert text.count(f"`{name}`") >= 1, f"{rel}: {name}"


def test_dm_reading_notes_in_both_languages() -> None:
    assert "only when you ask" in README and "newest 20 messages" in README
    assert "só quando você pede" in README_PT and "20 mensagens mais recentes" in README_PT
    for name in ("list_conversations", "read_conversation"):
        for text in READMES.values():
            rows = [line for line in text.splitlines() if line.startswith(f"| `{name}`")]
            assert len(rows) == 1 and "[EXPERIMENTAL]" in rows[0] and "messages" in rows[0]


def test_dm_reply_limits_in_both_languages() -> None:
    assert "wrote to you in the last 24 hours" in README
    assert "cannot start a conversation" in README
    assert "escreveu para você nas últimas 24 horas" in README_PT
    assert "Não é possível começar uma conversa" in README_PT


def test_readme_links_the_verified_matrix_in_both_languages() -> None:
    assert README.count("docs/VERIFIED.md") >= 1 and README_PT.count("docs/VERIFIED.md") >= 1


SCHEDULING = {
    "### Scheduled posts [EXPERIMENTAL]": (
        "runner uninstall",
        "schedule_grace_minutes",
        "Login Items",
        "on, awake and logged in",
        "systemd",
        "Task Scheduler",
        "UNVERIFIED",
    ),
    "### Posts agendados [EXPERIMENTAL]": (
        "runner uninstall",
        "schedule_grace_minutes",
        "Itens de Início",
        "ligado, acordado e com a sessão aberta",
        "systemd",
        "Agendador de Tarefas",
        "NÃO VERIFICADOS",
    ),
}


def _scheduling_section(heading: str) -> str:
    body = README_PT if "agendados" in heading else README
    start = body.index(f"{heading}\n")
    nxt = body.find("\n## ", start + 1)
    return body[start : nxt if nxt != -1 else len(body)]


@pytest.mark.parametrize("heading", list(SCHEDULING))
def test_the_scheduling_section_is_labelled_and_complete_in_both_languages(heading: str) -> None:
    section = _scheduling_section(heading)
    for phrase in SCHEDULING[heading]:
        assert phrase in section, phrase
    assert "runner resume" in section and "runner status" in section


def test_the_scheduling_sections_hold_no_personal_paths_or_secrets() -> None:
    for heading in SCHEDULING:
        section = _scheduling_section(heading)
        assert not re.search(r"/Users/|/home/|C:\\Users", section)
        assert not SECRET_NAMES.search(section)


def _uvx_launch_snippets(text: str) -> list[str]:
    """Every fenced block that launches the server through uvx (claude mcp add line or JSON entry)."""
    found = []
    for m in FENCE.finditer(text):
        body = m.group(2)
        if m.group(1) == "json" and '"uvx"' not in body and "/uvx" not in body:
            continue
        if "uvx" in body and ("serve" in body):
            found.append(body)
    return found


def test_every_uvx_launch_snippet_installs_keyring() -> None:
    snippets = _uvx_launch_snippets(DOCS_TEXT)
    assert len(snippets) >= 8
    for body in snippets:
        compact = re.sub(r'[",\[\]]+', " ", body)
        assert re.search(r"--with\s+keyring\b", compact) or "[keyring]" in body, body


def test_every_uvx_launch_line_in_docs_installs_keyring() -> None:
    for name in (
        "README.md",
        "README.pt-BR.md",
        "docs/en/claude-config.md",
        "docs/pt-BR/claude-config.md",
        "docs/bundle/feedhelm-connect-bundle.md",
    ):
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
            if "uvx" in line and "--from" in line and ("serve" in line or "setup" in line):
                assert "--with keyring" in line or "[keyring]" in line, (name, line)
