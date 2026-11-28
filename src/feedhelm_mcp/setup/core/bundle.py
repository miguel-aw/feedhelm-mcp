"""Pure builder of the one-file "paste this into your Claude" bundle.

Deterministic: same files in, same text out. Skill files are embedded verbatim inside fenced
blocks whose fence is longer than any backtick run in the content, so nested fences cannot
break the structure. The preamble is a static bilingual FILE TEXT (not a runtime message), so
it does not go through the i18n catalog.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Final

ENTRY_FILE: Final = "SKILL.md"
MIN_FENCE: Final = 3

# These lines are updated when the package is published.
INSTALL_LINES: Final[tuple[str, ...]] = (
    "The package is not published yet; this is a placeholder until the release:",
    "uvx --with keyring --from feedhelm-mcp feedhelm setup",
    "If it is already installed: feedhelm setup",
)

_PREAMBLE_PT: Final = "\n".join(
    (
        "## Como usar (pt-BR)",
        "",
        "Cole este arquivo inteiro numa conversa com o Claude (Claude Code ou Claude Desktop) "
        'e escreva: "instale este guia e me ajude a conectar meu Instagram".',
        "",
        "- No Claude Code: o Claude recria os arquivos abaixo em "
        "`~/.claude/skills/feedhelm-connect/` e segue o `SKILL.md`.",
        "- No Claude Desktop: mantenha este conteúdo como instruções do projeto e siga o `SKILL.md`.",
        "- Instalação: o Claude diz os comandos de instalação abaixo; VOCÊ os roda num terminal normal. "
        "O Claude nunca roda comandos de credenciais e nunca digita nem lê senha, código ou chave.",
        "",
    )
)

_PREAMBLE_EN: Final = "\n".join(
    (
        "## How to use (EN)",
        "",
        "Paste this whole file into a conversation with Claude (Claude Code or Claude Desktop) "
        'and write: "install this guide and help me connect my Instagram".',
        "",
        "- Claude Code: Claude recreates the files below under "
        "`~/.claude/skills/feedhelm-connect/` and follows `SKILL.md`.",
        "- Claude Desktop: keep this content as project instructions and follow `SKILL.md`.",
        "- Install: Claude tells the person the install commands below and the person runs them "
        "in a normal terminal. The assistant must never run `feedhelm credentials` commands "
        "itself, and must never type or read a password, code or secret.",
        "",
    )
)


def _normalize(text: str) -> str:
    out = text.replace("\r\n", "\n").replace("\r", "\n")
    return out if out.endswith("\n") else out + "\n"


def _order(names: Sequence[str]) -> list[str]:
    return sorted(names, key=lambda name: (name != ENTRY_FILE, name))


def fence_for(content: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", content)), default=0)
    return "`" * max(MIN_FENCE, longest + 1)


def _rules_block(skill_text: str) -> str:
    match = re.search(r"^## Hard rules.*?(?=^## |\Z)", skill_text, flags=re.MULTILINE | re.DOTALL)
    return match.group(0).rstrip("\n") + "\n" if match else ""


def build_bundle(files: Mapping[str, str], install_lines: Sequence[str]) -> str:
    normalized = {name: _normalize(text) for name, text in files.items()}
    parts = [
        "# feedhelm-connect: one-file guide (pt-BR / EN)\n",
        _PREAMBLE_PT,
        _PREAMBLE_EN,
        "## Always-on rules (copied from the skill)\n\n" + _rules_block(normalized.get(ENTRY_FILE, "")),
        "## Install (the person runs these)\n\n" + "\n".join(f"- {line}" for line in install_lines) + "\n",
    ]
    for name in _order(list(normalized)):
        content = normalized[name]
        fence = fence_for(content)
        parts.append(f"## FILE: {name}\n\n{fence}markdown\n{content}{fence}\n")
    return "\n".join(parts)
