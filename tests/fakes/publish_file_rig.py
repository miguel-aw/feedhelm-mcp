"""Fakes for the local-file Reel path: bucket values from a canary env, a fake store, a HEAD transport."""

from dataclasses import dataclass, field
from pathlib import Path

import httpx

from feedhelm_mcp.credentials.provider import SECRET_ENV_VARS, CredentialProvider
from feedhelm_mcp.publish.bucket import load_bucket_config
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.redact.redactor import Redactor
from tests.fakes.object_store import FakeObjectStore

BUCKET_VALUES = {
    "s3_access_key_id": "AKIAFILECANARY0000001",
    "s3_secret_access_key": "SECRETFILECANARY00000002",
    "s3_endpoint": "https://acct-file-canary.store.example.test",
    "s3_bucket": "file-canary-bucket",
    "media_public_base_url": "https://media.example.test/pub",
}


def bucket_env(**override: str | None) -> dict[str, str]:
    values = {**BUCKET_VALUES}
    for name, value in override.items():
        if value is None:
            values.pop(name, None)
        else:
            values[name] = value
    return {SECRET_ENV_VARS[n]: v for n, v in values.items()}  # type: ignore[index]


@dataclass
class HeadRecorder:
    """An httpx transport standing in for the public media host."""

    status: int = 200
    content_type: str = "video/mp4"
    length: int | None = None
    requests: list[httpx.Request] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        headers = {"content-type": self.content_type}
        if self.length is not None:
            headers["content-length"] = str(self.length)
        return httpx.Response(self.status, headers=headers)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def make_ports(
    store: FakeObjectStore,
    home: Path,
    head: HeadRecorder,
    *,
    env: dict[str, str] | None = None,
    extra_installed: bool = True,
) -> FilePorts:
    provider = CredentialProvider(Redactor(), env_file=None, environ=bucket_env() if env is None else env)
    return FilePorts(
        load_bucket=lambda: load_bucket_config(provider),
        store_factory=lambda config: store,
        extra_installed=lambda: extra_installed,
        home=lambda: home,
        head_transport=head.transport,
    )
