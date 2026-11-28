"""SSRF checks for model-supplied media URLs: table driven, resolver always injected."""

import ast
from pathlib import Path

import pytest

from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.publish.urls import UrlVerdict, check_public_url
from tests.fakes.resolver import FakeResolver

SRC = Path(__file__).resolve().parent.parent / "src" / "feedhelm_mcp" / "publish" / "urls.py"
GOOD = {"media.example.test": ["93.184.216.34"]}

REFUSED: list[tuple[str, str]] = [
    ("http://media.example.test/a.jpg", "publish.url_not_https"),
    ("ftp://media.example.test/a.jpg", "publish.url_not_https"),
    ("//media.example.test/a.jpg", "publish.url_not_https"),
    ("https://user:pw\x40media.example.test/a.jpg", "publish.url_userinfo"),
    ("https://user\x40media.example.test/a.jpg", "publish.url_userinfo"),
    ("https://media.example.test/café.jpg", "publish.url_not_ascii"),
    ("https://mídia.example.test/a.jpg", "publish.url_not_ascii"),
    ("https:///a.jpg", "publish.url_no_host"),
    ("https://media.example.test:8443/a.jpg", "publish.url_port"),
    ("https://media.example.test:99999/a.jpg", "publish.url_port"),
    ("https://10.0.0.1/a.jpg", "publish.url_private_address"),
    ("https://127.0.0.1/a.jpg", "publish.url_private_address"),
    ("https://169.254.169.254/latest/meta-data", "publish.url_private_address"),
    ("https://100.64.0.1/a.jpg", "publish.url_private_address"),
    ("https://198.18.0.1/a.jpg", "publish.url_private_address"),
    ("https://192.168.1.10/a.jpg", "publish.url_private_address"),
    ("https://[::1]/a.jpg", "publish.url_private_address"),
    ("https://[fd00::1]/a.jpg", "publish.url_private_address"),
    ("https://[::ffff:127.0.0.1]/a.jpg", "publish.url_private_address"),
    ("https://[64:ff9b::a00:1]/a.jpg", "publish.url_private_address"),
    ("https://127.0.0.1./a.jpg", "publish.url_private_address"),
    ("https://evil.example.test/a.jpg", "publish.url_private_address"),
    ("https://rebind.example.test/a.jpg", "publish.url_private_address"),
    ("https://unknown.example.test/a.jpg", "publish.url_unresolvable"),
    ("https://media.example.test/" + "a" * 2100, "publish.url_too_long"),
]

TABLE = {
    **GOOD,
    "evil.example.test": ["93.184.216.34", "10.0.0.5"],
    "rebind.example.test": ["::ffff:10.0.0.9"],
}


@pytest.mark.parametrize(("url", "key"), REFUSED)
async def test_refused_with_a_specific_key(url: str, key: str) -> None:
    verdict = await check_public_url(url, FakeResolver(TABLE))
    assert verdict.ok is False and verdict.problem_key == key


@pytest.mark.parametrize(
    "url",
    [
        "https://media.example.test/a.jpg",
        "https://media.example.test:443/a.jpg?x=1",
        "https://media.example.test./a.jpg",
        "https://MEDIA.example.test/a.jpg",
        "https://93.184.216.34/a.jpg",
        "https://[64:ff9b::5db8:d822]/a.jpg",
    ],
)
async def test_public_urls_are_accepted(url: str) -> None:
    verdict = await check_public_url(url, FakeResolver(TABLE))
    assert verdict == UrlVerdict(ok=True, problem_key=None, host=verdict.host) and verdict.host


async def test_trailing_dot_is_normalised_before_resolution() -> None:
    resolver = FakeResolver(TABLE)
    verdict = await check_public_url("https://media.example.test./a.jpg", resolver)
    assert verdict.ok and verdict.host == "media.example.test" and resolver.asked == ["media.example.test"]


async def test_all_resolved_addresses_must_be_global() -> None:
    verdict = await check_public_url("https://evil.example.test/a.jpg", FakeResolver(TABLE))
    assert verdict.problem_key == "publish.url_private_address"


async def test_resolver_failure_is_unresolvable() -> None:
    verdict = await check_public_url("https://media.example.test/a.jpg", FakeResolver(boom=True))
    assert verdict.problem_key == "publish.url_unresolvable"


async def test_literal_ip_never_asks_the_resolver() -> None:
    resolver = FakeResolver(TABLE)
    await check_public_url("https://93.184.216.34/a.jpg", resolver)
    assert resolver.asked == []


async def test_allowed_ports_can_be_widened() -> None:
    verdict = await check_public_url(
        "https://media.example.test:8443/a.jpg", FakeResolver(TABLE), allowed_ports=(443, 8443)
    )
    assert verdict.ok


async def test_verdict_never_contains_the_url() -> None:
    url = "https://media.example.test/a.jpg?secret=abc123"
    verdict = await check_public_url(url, FakeResolver(TABLE))
    assert "abc123" not in repr(verdict)
    refused = await check_public_url("http://media.example.test/a.jpg?secret=abc123", FakeResolver(TABLE))
    assert "abc123" not in repr(refused)


def test_only_system_resolver_touches_dns() -> None:
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    for func in [n for n in tree.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]:
        text = ast.get_source_segment(SRC.read_text(encoding="utf-8"), func) or ""
        if func.name != "system_resolver":
            assert "getaddrinfo" not in text and "socket" not in text, func.name
    imports = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert "socket" not in imports


def test_url_keys_are_bilingual() -> None:
    keys = {key for _, key in REFUSED}
    for key in keys:
        assert MESSAGES[key]["pt-BR"] != MESSAGES[key]["en"], key
