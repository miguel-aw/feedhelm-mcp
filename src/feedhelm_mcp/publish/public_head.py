"""Proves the public media URL is fetchable by an anonymous client before Meta is asked to fetch it.

Uses its own HTTP client: no redirects (a redirect could point at an internal host), no auth
header, no cookies, no body. The verdict holds a catalog key and a status code, never the URL.
"""

from dataclasses import dataclass

import httpx

from feedhelm_mcp import __version__

_NOT_PUBLIC = frozenset({401, 403, 404, 410})
PUBLIC_URL_PROBLEMS = frozenset(
    {
        "publish.public_url_redirect",
        "publish.public_url_not_public",
        "publish.public_url_wrong_type",
        "publish.public_url_size",
        "publish.public_url_unreachable",
    }
)


@dataclass(frozen=True)
class HeadVerdict:
    ok: bool
    problem_key: str | None
    status: int | None


def _refuse(key: str, status: int | None) -> HeadVerdict:
    return HeadVerdict(ok=False, problem_key=key, status=status)


def _judge(response: httpx.Response, expected_size: int, content_prefix: str) -> HeadVerdict:
    status = response.status_code
    if 300 <= status < 400:
        return _refuse("publish.public_url_redirect", status)
    if status in _NOT_PUBLIC:
        return _refuse("publish.public_url_not_public", status)
    if status != 200:
        return _refuse("publish.public_url_unreachable", status)
    if not response.headers.get("content-type", "").lower().startswith(content_prefix):
        return _refuse("publish.public_url_wrong_type", status)
    if response.headers.get("content-length", "") != str(expected_size):
        return _refuse("publish.public_url_size", status)
    return HeadVerdict(ok=True, problem_key=None, status=status)


async def head_check(
    url: str,
    expected_size: int,
    *,
    content_prefix: str = "video/",
    timeout: float,  # noqa: ASYNC109 - passed to httpx, not an asyncio timeout
    transport: httpx.AsyncBaseTransport | None = None,
) -> HeadVerdict:
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            headers={"User-Agent": f"feedhelm/{__version__}"},
            follow_redirects=False,
            transport=transport,
            trust_env=False,
        ) as client:
            response = await client.head(url)
    except httpx.HTTPError:
        return _refuse("publish.public_url_unreachable", None)
    return _judge(response, expected_size, content_prefix)
