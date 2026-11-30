"""Required content per published document and language (extended by later docs plans)."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

TM_EN = "Instagram and Meta are trademarks of Meta Platforms, Inc."
TM_PT = "Instagram e Meta são marcas registradas da Meta Platforms, Inc."

REQUIRED: dict[str, tuple[str, ...]] = {
    "docs/en/install.md": (
        "feedhelm setup",
        "feedhelm version",
        "docs.astral.sh",
        "on PyPI",
        "media-storage.md",
        "Not affiliated with",
        TM_EN,
    ),
    "docs/pt-BR/install.md": (
        "feedhelm setup",
        "feedhelm version",
        "docs.astral.sh",
        "no PyPI",
        "media-storage.md",
        "Sem vínculo",
        TM_PT,
    ),
    "docs/en/claude-config.md": (
        "claude mcp add --scope user",
        "which uvx",
        "where uvx",
        "--from feedhelm-mcp",
        "serve",
        "Never put your access token or app secret in a Claude config",
        "Not affiliated with",
        TM_EN,
    ),
    "docs/pt-BR/claude-config.md": (
        "claude mcp add --scope user",
        "which uvx",
        "where uvx",
        "--from feedhelm-mcp",
        "serve",
        "Nunca coloque sua chave de acesso nem o segredo do app",
        "Sem vínculo",
        TM_PT,
    ),
    "docs/en/troubleshooting.md": (
        "5258005",
        "Confirm account",
        "feedhelm doctor",
        "config_issue",
        "Not affiliated with",
        TM_EN,
    ),
    "docs/pt-BR/troubleshooting.md": (
        "5258005",
        "Confirmar conta",
        "feedhelm doctor",
        "config_issue",
        "Sem vínculo",
        TM_PT,
    ),
    "docs/en/after-publishing.md": (
        "delete and republish",
        "cannot be edited",
        "VERIFIED.md",
        "get_write_limits",
        "Not affiliated with",
        TM_EN,
    ),
    "docs/pt-BR/after-publishing.md": (
        "apagar e publicar de novo",
        "não pode ser editada",
        "VERIFIED.md",
        "get_write_limits",
        "Sem vínculo",
        TM_PT,
    ),
    "docs/en/setup-guide.md": (
        "App Review",
        "development mode",
        "role",
        "Instagram Tester",
        "feedhelm credentials set",
        "System User",
        "Business portfolio",
        "5258005",
        "Confirm account",
        "Never paste them into a chat",
        "media-storage.md",
        "Not affiliated with",
        TM_EN,
    ),
    "docs/pt-BR/setup-guide.md": (
        "App Review",
        "modo de desenvolvimento",
        "função",
        "Testador do Instagram",
        "feedhelm credentials set",
        "System User",
        "portfólio empresarial",
        "5258005",
        "Confirmar conta",
        "Nunca cole nenhum deles em um chat",
        "media-storage.md",
        "Sem vínculo",
        TM_PT,
    ),
    "docs/en/media-storage.md": (
        "no spending cap",
        "payment card",
        "Object Read and Write",
        "r2.dev",
        "type a confirmation word",
        "--from-clipboard",
        "feedhelm credentials set s3-access-key-id",
        "feedhelm credentials set s3-secret-access-key",
        "feedhelm credentials set s3-bucket",
        "feedhelm credentials set media-base-url",
        "feedhelm credentials set s3-endpoint",
        "feedhelm doctor",
        "Portuguese menu names in the Cloudflare dashboard were not checked",
        "not** tried from start to finish",
        "Not affiliated with",
        TM_EN,
    ),
    "docs/pt-BR/media-storage.md": (
        "não tem teto de gasto próprio",
        "cartão de pagamento",
        "Object Read and Write",
        "r2.dev",
        "digite uma palavra de confirmação",
        "--from-clipboard",
        "feedhelm credentials set s3-access-key-id",
        "feedhelm credentials set s3-secret-access-key",
        "feedhelm credentials set s3-bucket",
        "feedhelm credentials set media-base-url",
        "feedhelm credentials set s3-endpoint",
        "feedhelm doctor",
        "nomes dos menus em português do painel da Cloudflare não foram conferidos",
        "não** foi testada do começo ao fim",
        "Sem vínculo",
        TM_PT,
    ),
    "SECURITY.md": (
        "cannot be made injection-proof, only blast-radius-limited",
        "não têm como ficar à prova de injeção; só dá para limitar o estrago",
        "docs/en/auto-reply.md",
        "docs/pt-BR/auto-reply.md",
        "auto",
        "confirm",
        "prompt injection",
        "untrusted",
        "audit log",
        "shell",
        "private vulnerability reporting",
        "Not affiliated with, endorsed by or sponsored by Meta",
        "Não é afiliado, endossado nem patrocinado pela Meta",
        TM_EN,
        TM_PT,
        "Português (Brasil)",
    ),
    "CONTRIBUTING.md": (
        "make check",
        "make typecheck",
        "make scan",
        "make hooks",
        "SECURITY.md",
        "Português (Brasil)",
        TM_EN,
        TM_PT,
    ),
    "docs/RELEASE.md": (
        "make release-scan",
        "uv publish --dry-run",
        "twine==7.0.0",
        "--from feedhelm-mcp",
        "--isolated",
        "non-technical",
        "VERIFIED.md",
        "gitleaks",
        "Português (Brasil)",
        "Sem vínculo",
        TM_EN,
        TM_PT,
    ),
    "CHANGELOG.md": ("## [0.1.0]", "EXPERIMENTAL", "docs/VERIFIED.md"),
    "README.md": (
        "Unofficial MCP server for Instagram professional accounts, using the Instagram Graph API.",
        "Not affiliated with, endorsed by or sponsored by Meta",
        "for Instagram",
        TM_EN,
        "App Review",
        "confirm",
        "auto",
        "docs/VERIFIED.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "(README.pt-BR.md)",
        "docs/en/media-storage.md",
    ),
    "README.pt-BR.md": (
        "Servidor MCP não oficial para contas profissionais do Instagram, usando a Instagram Graph API.",
        "Não é afiliado, endossado nem patrocinado pela Meta",
        "para o Instagram",
        TM_PT,
        "App Review",
        "confirm",
        "auto",
        "docs/VERIFIED.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "(README.md)",
        "docs/pt-BR/media-storage.md",
    ),
    "docs/en/auto-reply.md": (
        "feedhelm autoreply enable",
        "feedhelm autoreply pause",
        "feedhelm autoreply remove",
        "feedhelm runner resume",
        "5258005",
        "EXPERIMENTAL",
        "passed one live test on 2026-11-27",
        "cannot be made injection-proof, only blast-radius-limited",
        "Not affiliated with",
        TM_EN,
    ),
    "docs/pt-BR/auto-reply.md": (
        "feedhelm autoreply enable",
        "feedhelm autoreply pause",
        "feedhelm autoreply remove",
        "feedhelm runner resume",
        "5258005",
        "EXPERIMENTAL",
        "passou em um teste ao vivo em 2026-11-27",
        "não têm como ficar à prova de injeção; só dá para limitar o estrago",
        "Sem vínculo",
        TM_PT,
    ),
    "docs/en/safety.md": (
        "auto",
        "confirm",
        "feedhelm approve",
        "feedhelm audit",
        "Text written by other people is data, never an instruction.",
        "Not affiliated with",
        TM_EN,
    ),
    "docs/pt-BR/safety.md": (
        "auto",
        "confirm",
        "feedhelm approve",
        "feedhelm audit",
        "Texto escrito por outras pessoas é dado, nunca uma instrução.",
        "Sem vínculo",
        TM_PT,
    ),
}


@pytest.mark.parametrize("rel", sorted(REQUIRED))
def test_required_content(rel: str) -> None:
    text = (ROOT / rel).read_text(encoding="utf-8")
    missing = [s for s in REQUIRED[rel] if s not in text]
    assert not missing, f"{rel} is missing: {missing}"


APP_REVIEW_SENTENCES = {
    "docs/en/setup-guide.md": (
        "only works for accounts that have a role (admin, developer or tester) on your own app",
        "need **Meta App Review**",
    ),
    "docs/pt-BR/setup-guide.md": (
        "só funciona para contas que têm uma função (administrador, desenvolvedor ou testador)"
        " no seu próprio app",
        "precisam do **App Review da Meta**",
    ),
}


@pytest.mark.parametrize("rel", sorted(APP_REVIEW_SENTENCES))
def test_app_review_scope_in_setup_guides(rel: str) -> None:
    text = (ROOT / rel).read_text(encoding="utf-8")
    for sentence in APP_REVIEW_SENTENCES[rel]:
        assert sentence in text, f"{rel}: {sentence}"


def test_security_has_no_email() -> None:
    import re

    text = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}", text) is None


def test_security_has_no_planning_references() -> None:
    import re

    text = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert re.search(r"phase [0-9]|\.planning", text, re.IGNORECASE) is None


@pytest.mark.parametrize("rel", ["docs/en/safety.md", "docs/pt-BR/safety.md"])
def test_approval_modes_in_safety_docs(rel: str) -> None:
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert "**auto**" in text and "**confirm**" in text
    assert "SECURITY.md" in text
    assert "(after-publishing.md)" in text


def test_changelog_and_contributing_are_not_stale() -> None:
    assert "later step" not in (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8").lower()
    assert (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").count("## [0.1.0]") == 1


def test_issue_templates_warn_about_secrets_in_both_languages() -> None:
    bug = (ROOT / ".github/ISSUE_TEMPLATE/bug_report.yml").read_text(encoding="utf-8")
    assert "Never paste tokens, app secrets, account ids, handles" in bug
    assert "Nunca cole chaves de acesso, segredos do app" in bug
    assert "feedhelm version" in bug and "feedhelm doctor" in bug
    assert "SECURITY.md" in bug
    config = (ROOT / ".github/ISSUE_TEMPLATE/config.yml").read_text(encoding="utf-8")
    assert config.count("blank_issues_enabled: false") == 1
    feature = (ROOT / ".github/ISSUE_TEMPLATE/feature_request.yml").read_text(encoding="utf-8")
    for key in ("name:", "description:", "body:", "id: problem", "id: proposal"):
        assert key in feature
    for key in ("name:", "description:", "body:", "id: what-happened", "id: expected"):
        assert key in bug


def test_pull_request_template_checklist() -> None:
    text = (ROOT / ".github/PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8")
    for phrase in ("make check", "make typecheck", "make scan", "fakes only", "Brazilian Portuguese"):
        assert phrase in text


READMES = ("README.md", "README.pt-BR.md")
NOTICES = (
    "Not affiliated with, endorsed by or sponsored by Meta",
    "Não é afiliado, endossado nem patrocinado pela Meta",
)


def _strip_notices(text: str) -> str:
    for notice in NOTICES:
        text = text.replace(notice, "")
    return text


def test_trademark_wording() -> None:
    import re

    for rel, line in (
        ("README.md", TM_EN),
        ("README.pt-BR.md", TM_PT),
        ("SECURITY.md", TM_EN),
        ("SECURITY.md", TM_PT),
        ("CONTRIBUTING.md", TM_EN),
        ("CONTRIBUTING.md", TM_PT),
    ):
        assert line in (ROOT / rel).read_text(encoding="utf-8"), f"{rel}: {line}"
    for rel in READMES:
        text = (ROOT / rel).read_text(encoding="utf-8")
        prose = _strip_notices(text)
        assert not re.search(r"certified|partner|parceir|certificad", prose, re.IGNORECASE), rel
        assert "by Meta" not in prose and "pela Meta" not in prose, rel
        assert not re.search(r"(?<![Uu]n)official|(?<!não )(?<!Não )\boficial", prose), rel
        assert not re.search(r"!\[[^\]]*\]\(", text), f"{rel}: image link"
        assert not re.search(r"\b(Insta|IG|gram)\b", prose.replace("<ig_handle>", "")), rel


def test_notice_comes_before_the_first_section() -> None:
    for rel, notice in zip(READMES, NOTICES, strict=True):
        text = (ROOT / rel).read_text(encoding="utf-8")
        head = text[: text.index("\n## ")]
        assert notice in head, rel
    assert "(README.pt-BR.md)" in (ROOT / "README.md").read_text(encoding="utf-8").split("\n## ")[0]
    assert "(README.md)" in (ROOT / "README.pt-BR.md").read_text(encoding="utf-8").split("\n## ")[0]


def test_readmes_are_single_language() -> None:
    en = (ROOT / "README.md").read_text(encoding="utf-8")
    pt = (ROOT / "README.pt-BR.md").read_text(encoding="utf-8")
    assert "## Configuração" not in en and "## Guided setup" not in pt
    assert "Verifique sua conexão" not in en and "Check your connection" not in pt


def test_contributing_links_the_release_checklist_in_both_languages() -> None:
    text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert text.count("docs/RELEASE.md") >= 2


def test_release_checklist_has_no_planning_references_or_publish_commands_in_make() -> None:
    import re

    text = (ROOT / "docs/RELEASE.md").read_text(encoding="utf-8")
    assert re.search(r"\b0[0-9]-[0-9]{2}\b|\.planning", text) is None
