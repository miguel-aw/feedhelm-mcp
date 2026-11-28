"""Async Graph HTTP client factory."""

import httpx
import pytest
import respx
from respx.models import AllMockedAssertionError

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.graph.http import build_async_client


def test_default_base_url() -> None:
    client = build_async_client(load_settings().settings)
    assert str(client.base_url) == "https://graph.facebook.com/v27.0/"
    assert isinstance(client, httpx.AsyncClient)


def test_custom_host_and_version() -> None:
    settings = load_settings(overrides={"graph_host": "graph.example.org", "graph_version": "v30.1"}).settings
    assert str(build_async_client(settings).base_url) == "https://graph.example.org/v30.1/"


def test_timeout_from_settings() -> None:
    client = build_async_client(load_settings(overrides={"http_timeout_seconds": 12.5}).settings)
    assert client.timeout == httpx.Timeout(12.5)


def test_no_auth_no_default_params_no_redirects() -> None:
    client = build_async_client(load_settings().settings)
    assert "authorization" not in {k.lower() for k in client.headers}
    assert len(client.params) == 0
    assert client.follow_redirects is False
    assert client.headers["user-agent"].startswith("feedhelm/")


async def test_request_hits_fake_graph(fake_graph: respx.MockRouter) -> None:
    route = fake_graph.get("/v27.0/me_probe").respond(200, json={"ok": True})
    async with build_async_client(load_settings().settings) as client:
        response = await client.get("me_probe")
    assert response.json() == {"ok": True}
    assert route.called


async def test_unmocked_host_is_blocked(fake_graph: respx.MockRouter) -> None:
    async with build_async_client(load_settings().settings) as client:
        with pytest.raises(AllMockedAssertionError):
            await client.get("https://other.example.org/x")


async def test_transport_param_is_used() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"path": request.url.path}))
    async with build_async_client(load_settings().settings, transport=transport) as client:
        response = await client.get("probe")
    assert response.json() == {"path": "/v27.0/probe"}


def test_import_creates_no_client() -> None:
    import feedhelm_mcp.graph.http as module

    assert not [v for v in vars(module).values() if isinstance(v, httpx.AsyncClient)]
