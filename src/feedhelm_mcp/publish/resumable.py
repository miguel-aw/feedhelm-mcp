"""Route B: Meta's resumable Reel upload (EXPERIMENTAL, UNVERIFIED, off by default).

This is the one place the access token leaves for a second host, so it has its own client:
the URL is built only from the constant host, a redirect is never followed, the body is streamed
in small chunks, the call is sent once (never retried), and every failure is a plain catalog key.
"""

import re
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Final

import httpx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.executor import PublishFailedError

RUPLOAD_HOST: Final = "rupload.facebook.com"
_ALLOWED_HOST: Final = "rupload.facebook.com"
FACEBOOK_LOGIN_HOST: Final = "graph.facebook.com"
CHUNK_BYTES: Final = 1024 * 1024
KEY_FAILED: Final = "publish.resumable_upload_failed"
_CONTAINER_ID: Final = re.compile(r"^\d{1,40}$")


def route_allowed(settings: Settings) -> str | None:
    """None when Route B may run; otherwise the catalog key naming what is missing."""
    if settings.reels_upload_route != "resumable":
        return "publish.resumable_off"
    if not settings.experimental_resumable_upload:
        return "publish.resumable_needs_flag"
    if settings.graph_host != FACEBOOK_LOGIN_HOST:
        return "publish.resumable_needs_facebook_login"
    return None


def _chunks(path: Path) -> AsyncIterator[bytes]:
    async def generate() -> AsyncIterator[bytes]:
        with path.open("rb") as handle:
            while chunk := handle.read(CHUNK_BYTES):
                yield chunk

    return generate()


class ResumableUploader:
    """Uploads one file to one container. The token lives only inside a closure."""

    def __init__(
        self,
        token: SecretStr,
        *,
        version: str,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._authorization: Callable[[], str] = lambda: f"OAuth {token.get_secret_value()}"
        self._version = version
        self._timeout = timeout
        self._transport = transport

    def __repr__(self) -> str:
        return "ResumableUploader()"

    def _url(self, container_id: str) -> str:
        if RUPLOAD_HOST != _ALLOWED_HOST or not _CONTAINER_ID.match(container_id):
            raise PublishFailedError(KEY_FAILED)
        return f"https://{RUPLOAD_HOST}/ig-api-upload/{self._version}/{container_id}"

    async def upload(self, container_id: str, path: Path, size: int) -> None:
        url = self._url(container_id)
        headers = {
            "Authorization": self._authorization(),
            "offset": "0",
            "file_size": str(size),
            "Content-Length": str(size),
        }
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout), follow_redirects=False, transport=self._transport
            ) as client:
                response = await client.post(url, headers=headers, content=_chunks(path))
            ok = response.status_code == 200 and response.json().get("success") is True
        except (httpx.HTTPError, ValueError, OSError, AttributeError):
            raise PublishFailedError(KEY_FAILED) from None
        if not ok:
            raise PublishFailedError(KEY_FAILED)
