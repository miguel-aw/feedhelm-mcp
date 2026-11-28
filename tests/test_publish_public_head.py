"""HEAD check of the public media URL: anonymous, no redirects, one request, no URL in the verdict."""

import dataclasses
from collections.abc import Iterator

import httpx
import pytest
import respx

from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.publish.public_head import HeadVerdict, head_check

URL = "https://media.example.test/pub/feedhelm/0123456789abcdef0123456789abcdef.mp4"
HOST = "https://media.example.test"
SIZE = 1234


@pytest.fixture
def media() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=HOST, assert_all_called=False, assert_all_mocked=True) as router:
        yield router


def _ok_headers(**over: str) -> dict[str, str]:
    return {"content-type": "video/mp4", "content-length": str(SIZE), **over}


async def test_ok(media: respx.MockRouter):
    route = media.head("/pub/feedhelm/0123456789abcdef0123456789abcdef.mp4").respond(
        200, headers=_ok_headers()
    )
    verdict = await head_check(URL, SIZE, timeout=5)
    assert verdict == HeadVerdict(ok=True, problem_key=None, status=200)
    assert route.call_count == 1


async def test_quicktime_is_a_video_type(media: respx.MockRouter):
    media.head(url__regex=r".*").respond(200, headers=_ok_headers(**{"content-type": "video/quicktime"}))
    assert (await head_check(URL, SIZE, timeout=5)).ok


@pytest.mark.parametrize("status", [301, 302, 307])
async def test_redirect_is_not_followed(media: respx.MockRouter, status: int):
    route = media.head(url__regex=r".*").respond(
        status, headers={"location": "https://internal.example.test/x"}
    )
    verdict = await head_check(URL, SIZE, timeout=5)
    assert verdict.problem_key == "publish.public_url_redirect" and verdict.status == status
    assert route.call_count == 1
    assert len(media.calls) == 1


@pytest.mark.parametrize("status", [401, 403, 404, 410])
async def test_not_public(media: respx.MockRouter, status: int):
    media.head(url__regex=r".*").respond(status)
    verdict = await head_check(URL, SIZE, timeout=5)
    assert verdict.problem_key == "publish.public_url_not_public" and verdict.status == status


async def test_server_error_is_unreachable(media: respx.MockRouter):
    media.head(url__regex=r".*").respond(503)
    verdict = await head_check(URL, SIZE, timeout=5)
    assert verdict.problem_key == "publish.public_url_unreachable" and verdict.status == 503


async def test_wrong_type(media: respx.MockRouter):
    media.head(url__regex=r".*").respond(200, headers=_ok_headers(**{"content-type": "text/html"}))
    assert (await head_check(URL, SIZE, timeout=5)).problem_key == "publish.public_url_wrong_type"


async def test_size_mismatch_and_missing_length(media: respx.MockRouter):
    media.head(url__regex=r".*").respond(200, headers=_ok_headers(**{"content-length": "99"}))
    assert (await head_check(URL, SIZE, timeout=5)).problem_key == "publish.public_url_size"
    media.head(url__regex=r".*").respond(200, headers={"content-type": "video/mp4"})
    assert (await head_check(URL, SIZE, timeout=5)).problem_key == "publish.public_url_size"


async def test_timeout_and_transport_errors(media: respx.MockRouter):
    media.head(url__regex=r".*").mock(side_effect=httpx.ConnectTimeout("slow"))
    verdict = await head_check(URL, SIZE, timeout=5)
    assert verdict.problem_key == "publish.public_url_unreachable" and verdict.status is None
    media.head(url__regex=r".*").mock(side_effect=httpx.ConnectError("down"))
    assert (await head_check(URL, SIZE, timeout=5)).problem_key == "publish.public_url_unreachable"


async def test_request_is_anonymous(media: respx.MockRouter, canary: str):
    media.head(url__regex=r".*").respond(200, headers=_ok_headers())
    await head_check(URL, SIZE, timeout=5)
    request = media.calls.last.request
    assert request.method == "HEAD"
    assert "authorization" not in {k.lower() for k in request.headers}
    assert "cookie" not in {k.lower() for k in request.headers}
    assert canary not in str(request.headers) + str(request.url)


async def test_verdict_never_holds_the_url(media: respx.MockRouter):
    media.head(url__regex=r".*").respond(404)
    verdict = await head_check(URL, SIZE, timeout=5)
    assert "media.example.test" not in repr(dataclasses.asdict(verdict))


async def test_injected_transport_is_used():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers=_ok_headers())

    verdict = await head_check(URL, SIZE, timeout=5, transport=httpx.MockTransport(handler))
    assert verdict.ok


def test_catalog_keys():
    for key in (
        "publish.public_url_redirect",
        "publish.public_url_not_public",
        "publish.public_url_wrong_type",
        "publish.public_url_size",
        "publish.public_url_unreachable",
    ):
        assert MESSAGES[key]["en"] and MESSAGES[key]["pt-BR"]
