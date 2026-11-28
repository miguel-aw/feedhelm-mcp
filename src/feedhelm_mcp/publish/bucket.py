"""Bucket configuration for Reels uploaded from a local file.

All five values come from the secret chain (environment, keychain, .env) and are held as
SecretStr. A bucket name can be shorter than the redactor's minimum, so no value is ever put
into a status, a message or a log: statuses carry secret NAMES only.
"""

from typing import Final, Literal, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr

from feedhelm_mcp.credentials.provider import SecretName, TokenLookup
from feedhelm_mcp.publish.urls import check_url_shape

type BucketState = Literal["configured", "partial", "not_configured", "invalid_base_url"]

BUCKET_SECRET_NAMES: Final[tuple[SecretName, ...]] = (
    "s3_access_key_id",
    "s3_secret_access_key",
    "s3_endpoint",
    "s3_bucket",
    "media_public_base_url",
)
_STATUS_KEYS: Final[dict[BucketState, str]] = {
    "configured": "publish.bucket_status.configured",
    "partial": "publish.bucket_status.partial",
    "not_configured": "publish.bucket_status.not_configured",
    "invalid_base_url": "publish.bucket_status.invalid_base_url",
}


class SecretSource(Protocol):
    def get_secret(self, name: SecretName) -> TokenLookup | None: ...


class BucketStatus(BaseModel):
    """Where the bucket configuration stands. Names of missing secrets only, never a value."""

    model_config = ConfigDict(frozen=True)

    status: BucketState
    missing: tuple[SecretName, ...]

    @property
    def key(self) -> str:
        return _STATUS_KEYS[self.status]


class BucketConfig(BaseModel):
    """A complete, valid bucket configuration; every field is a SecretStr."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    access_key_id: SecretStr
    secret_access_key: SecretStr
    endpoint: SecretStr
    bucket: SecretStr
    public_base_url: SecretStr


def normalise_base_url(raw: str) -> str | None:
    """The base URL without trailing slashes, or None when it is not a valid public https URL."""
    if not check_url_shape(raw).ok:
        return None
    parts = urlsplit(raw)
    if parts.query or parts.fragment or "?" in raw or "#" in raw:
        return None
    return raw.rstrip("/")


def load_bucket_config(source: SecretSource) -> tuple[BucketStatus, BucketConfig | None]:
    found: dict[SecretName, str] = {}
    for name in BUCKET_SECRET_NAMES:
        lookup = source.get_secret(name)
        if lookup is not None:
            found[name] = lookup.value.get_secret_value()
    missing = tuple(name for name in BUCKET_SECRET_NAMES if name not in found)
    if len(missing) == len(BUCKET_SECRET_NAMES):
        return BucketStatus(status="not_configured", missing=missing), None
    if missing:
        return BucketStatus(status="partial", missing=missing), None
    base = normalise_base_url(found["media_public_base_url"])
    if base is None:
        return BucketStatus(status="invalid_base_url", missing=()), None
    config = BucketConfig(
        access_key_id=SecretStr(found["s3_access_key_id"]),
        secret_access_key=SecretStr(found["s3_secret_access_key"]),
        endpoint=SecretStr(found["s3_endpoint"]),
        bucket=SecretStr(found["s3_bucket"]),
        public_base_url=SecretStr(base),
    )
    return BucketStatus(status="configured", missing=()), config


def _base(config: BucketConfig) -> str:
    return config.public_base_url.get_secret_value()


def public_url_for(config: BucketConfig, key: str) -> str:
    """The URL Meta will fetch: the configured public base plus the object key. Never derived
    from the private service address."""
    return f"{_base(config)}/{key}"


def is_r2_dev_url(config: BucketConfig) -> bool:
    """True for a Cloudflare r2.dev address (rate limited, not meant for production use)."""
    host = (urlsplit(_base(config)).hostname or "").lower()
    return host == "r2.dev" or host.endswith(".r2.dev")
