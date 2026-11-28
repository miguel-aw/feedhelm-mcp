"""Route B uploader: disabled by default, host-locked, streamed, never retried. Fakes only."""

import inspect
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.publish import resumable
from feedhelm_mcp.publish.executor import PublishFailedError
from feedhelm_mcp.publish.resumable import RUPLOAD_HOST, ResumableUploader, route_allowed
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.rupload import Recorder

CONTAINER = "17910000099"
TOKEN = "tok-canary-123456"


def _settings(**kw: object) -> Settings:
    base: dict[str, object] = {"reels_upload_route": "resumable", "experimental_resumable_upload": True}
    return Settings(**{**base, **kw})  # type: ignore[arg-type]


def _uploader(rec: Recorder, token: str = TOKEN) -> ResumableUploader:
    return ResumableUploader(SecretStr(token), version="v27.0", timeout=5.0, transport=rec)


def _file(tmp_path: Path, size: int) -> Path:
    path = tmp_path / "v.mp4"
    path.write_bytes(b"\x01" * size)
    return path


def test_route_off_by_default() -> None:
    assert route_allowed(Settings()) == "publish.resumable_off"


def test_route_needs_the_flag() -> None:
    assert route_allowed(_settings(experimental_resumable_upload=False)) == "publish.resumable_needs_flag"


def test_route_needs_facebook_login() -> None:
    assert (
        route_allowed(_settings(graph_host="graph.instagram.com")) == "publish.resumable_needs_facebook_login"
    )


def test_route_allowed_when_fully_enabled() -> None:
    assert route_allowed(_settings()) is None


async def test_upload_sends_one_post_with_oauth_headers(tmp_path: Path) -> None:
    rec = Recorder()
    path = _file(tmp_path, 1000)
    await _uploader(rec).upload(CONTAINER, path, 1000)
    assert len(rec.requests) == 1
    req = rec.requests[0]
    assert req.method == "POST" and req.url.host == "rupload.facebook.com"
    assert req.url.path == f"/ig-api-upload/v27.0/{CONTAINER}"
    assert req.headers["authorization"] == "OAuth tok-canary-123456"
    assert req.headers["offset"] == "0" and req.headers["file_size"] == "1000"
    assert sum(rec.sizes) == 1000


async def test_body_is_streamed_in_small_chunks(tmp_path: Path) -> None:
    rec = Recorder()
    size = 3 * 1024 * 1024 + 17
    await _uploader(rec).upload(CONTAINER, _file(tmp_path, size), size)
    assert sum(rec.sizes) == size
    assert max(rec.sizes) <= 1024 * 1024 and len(rec.sizes) >= 3


async def test_other_host_is_refused_before_sending(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rec = Recorder()
    monkeypatch.setattr(resumable, "RUPLOAD_HOST", "evil.example.test")
    with pytest.raises(PublishFailedError):
        await _uploader(rec).upload(CONTAINER, _file(tmp_path, 10), 10)
    assert rec.requests == []


async def test_container_id_cannot_redirect_the_request(tmp_path: Path) -> None:
    rec = Recorder()
    with pytest.raises(PublishFailedError):
        await _uploader(rec).upload("../evil/1", _file(tmp_path, 10), 10)
    assert rec.requests == []


async def test_redirect_is_not_followed(tmp_path: Path) -> None:
    class Redirect(Recorder):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            await super().handle_async_request(request)
            return httpx.Response(302, headers={"location": "https://evil.example.test/x"}, request=request)

    rec = Redirect()
    with pytest.raises(PublishFailedError):
        await _uploader(rec).upload(CONTAINER, _file(tmp_path, 10), 10)
    assert len(rec.requests) == 1 and rec.requests[0].url.host == RUPLOAD_HOST


@pytest.mark.parametrize(
    "rec", [Recorder(status=500), Recorder(body={"success": False}), Recorder(body={"nope": 1})]
)
async def test_failure_is_one_call_and_a_plain_key(tmp_path: Path, rec: Recorder) -> None:
    with pytest.raises(PublishFailedError) as info:
        await _uploader(rec).upload(CONTAINER, _file(tmp_path, 10), 10)
    assert info.value.hint_key == "publish.resumable_upload_failed"
    assert len(rec.requests) == 1


async def test_token_never_leaks_through_errors(tmp_path: Path, canary: str) -> None:
    rec = Recorder(status=500)
    with pytest.raises(PublishFailedError) as info:
        await _uploader(rec, token=canary).upload(CONTAINER, _file(tmp_path, 10), 10)
    assert canary not in repr(info.value) and canary not in str(info.value)
    assert canary not in t(info.value.hint_key, "en") and canary not in t(info.value.hint_key, "pt-BR")


def test_token_is_not_an_attribute() -> None:
    up = _uploader(Recorder(), token="tok-canary-attr-1234")
    for name in dir(up):
        if name.startswith("__") and not name.startswith("_ResumableUploader"):
            continue
        assert "tok-canary-attr-1234" not in repr(getattr(up, name, ""))
    assert "tok-canary-attr-1234" not in repr(up) and "tok-canary-attr-1234" not in str(vars(up))


def test_runtime_factory_binds_the_token(canary: str) -> None:
    rt = ReadRuntime(
        Settings(), SecretStr(canary), Redactor(), "en", token_source="env",
    )  # fmt: skip
    up = rt.resumable_uploader()
    assert isinstance(up, ResumableUploader)
    assert canary not in repr(up) and canary not in str(vars(up))
    assert "resumable" in inspect.getsource(ReadRuntime)


def test_messages_exist_in_both_languages() -> None:
    for key in (
        "publish.resumable_off",
        "publish.resumable_needs_flag",
        "publish.resumable_needs_facebook_login",
        "publish.resumable_upload_failed",
        "publish.resumable_unverified",
    ):
        assert t(key, "en") != key and t(key, "pt-BR") != key
    assert "UNVERIFIED" in t("publish.resumable_unverified", "en")
