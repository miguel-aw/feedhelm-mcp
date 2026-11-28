"""feedhelm audit: localized output, --json, --tool, --limit, canary."""

import json
from pathlib import Path

import pytest

from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import KEY_PATTERN
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME, AuditEntry, AuditLog
from tests.fakes.clock import FakeWallClock


def _seed(*tools: str, secret: str | None = None) -> None:
    r = Redactor()
    if secret:
        r.register(secret)
    log = AuditLog(
        state_dir() / AUDIT_FILE_NAME, max_bytes=1_000_000, keep_files=5, redactor=r, clock=FakeWallClock()
    )
    for tool in tools:
        log.append(
            AuditEntry(
                tool=tool,
                capability="comments",
                event="done",
                mode="auto",
                payload_hash="h" * 64,
                payload={"text": secret or "hi"},
                result_id="999",
            )
        )


def _no_key_lines(text: str) -> None:
    for line in text.splitlines():
        assert not KEY_PATTERN.match(line.strip())


def test_empty_is_plain_and_exit_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main.main(["audit", "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert out.strip() and "audit." not in out
    assert cli_main.main(["audit", "--lang", "pt-BR"]) == 0
    assert capsys.readouterr().out != out


def test_language_changes_headings(capsys: pytest.CaptureFixture[str]) -> None:
    _seed("demo_a", "demo_b")
    cli_main.main(["audit", "--lang", "en"])
    en = capsys.readouterr().out
    cli_main.main(["audit", "--lang", "pt-BR"])
    pt = capsys.readouterr().out
    assert "demo_a" in en and "demo_a" in pt and en.splitlines()[0] != pt.splitlines()[0]
    assert "999" in en
    _no_key_lines(en + pt)


def test_json_limit_and_tool(capsys: pytest.CaptureFixture[str]) -> None:
    _seed("a", "b", "a")
    assert cli_main.main(["audit", "--json", "--limit", "2"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 2
    cli_main.main(["audit", "--json", "--tool", "b"])
    assert [e["tool"] for e in json.loads(capsys.readouterr().out)] == ["b"]


def test_canary_absent(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, canary: str
) -> None:
    secret = canary + "-secretvalue"
    _seed("demo", secret=secret)
    monkeypatch.setenv("FEEDHELM_ACCESS_TOKEN", secret)
    cli_main.main(["audit"])
    cli_main.main(["audit", "--json"])
    out, err = capsys.readouterr()
    assert secret not in out and secret not in err


def test_parser_has_audit(tmp_path: Path) -> None:
    args = cli_main.build_parser().parse_args(["audit", "--limit", "5", "--tool", "x", "--json"])
    assert (args.command, args.limit, args.tool, args.json) == ("audit", 5, "x", True)
