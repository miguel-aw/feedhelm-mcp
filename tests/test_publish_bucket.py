"""BucketConfig loader: complete and valid only, names never values."""

import pytest
from pydantic import SecretStr

from feedhelm_mcp.credentials.provider import SECRET_ENV_VARS, CredentialProvider
from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.publish.bucket import (
    BucketConfig,
    BucketStatus,
    is_r2_dev_url,
    load_bucket_config,
    public_url_for,
)
from feedhelm_mcp.redact.redactor import Redactor

NAMES = ("s3_access_key_id", "s3_secret_access_key", "s3_endpoint", "s3_bucket", "media_public_base_url")
VALUES = {
    "s3_access_key_id": "AKIACANARY00000001",
    "s3_secret_access_key": "SECRETCANARY00000002",
    "s3_endpoint": "https://acct.store.example.test",
    "s3_bucket": "canary-bucket-name",
    "media_public_base_url": "https://media.example.test/pub",
}


def _provider(values: dict[str, str]) -> CredentialProvider:
    env = {SECRET_ENV_VARS[name]: value for name, value in values.items()}  # type: ignore[index]
    return CredentialProvider(Redactor(), env_file=None, environ=env)


def test_configured_when_all_five_valid():
    status, config = load_bucket_config(_provider(VALUES))
    assert status.status == "configured" and status.missing == ()
    assert isinstance(config, BucketConfig)
    assert config.access_key_id.get_secret_value() == VALUES["s3_access_key_id"]
    assert config.secret_access_key.get_secret_value() == VALUES["s3_secret_access_key"]
    assert config.endpoint.get_secret_value() == VALUES["s3_endpoint"]
    assert config.bucket.get_secret_value() == VALUES["s3_bucket"]
    assert config.public_base_url.get_secret_value() == VALUES["media_public_base_url"]


def test_not_configured_when_none():
    status, config = load_bucket_config(_provider({}))
    assert status == BucketStatus(status="not_configured", missing=NAMES)
    assert config is None


@pytest.mark.parametrize("gone", NAMES)
def test_partial_lists_missing_names_only(gone):
    values = {k: v for k, v in VALUES.items() if k != gone}
    status, config = load_bucket_config(_provider(values))
    assert status.status == "partial" and status.missing == (gone,)
    assert config is None
    for value in VALUES.values():
        assert value not in repr(status) and value not in status.model_dump_json()


@pytest.mark.parametrize(
    "url",
    [
        "http://media.example.test",
        "https://",
        "https:///path",
        "https://media.example.test/p?x=1",
        "https://media.example.test/p#frag",
        "https://user:pw" + chr(64) + "media.example.test",
        "https://127.0.0.1/p",
        "https://10.0.0.5/p",
        "https://[::1]/p",
        "ftp://media.example.test",
        "media.example.test",
        "https://média.example.test",
    ],
)
def test_invalid_base_url(url):
    status, config = load_bucket_config(_provider({**VALUES, "media_public_base_url": url}))
    assert status.status == "invalid_base_url" and status.missing == ()
    assert config is None
    assert url not in repr(status) and url not in status.model_dump_json()


def test_trailing_slash_normalised():
    values = {**VALUES, "media_public_base_url": "https://media.example.test/pub///"}
    _, config = load_bucket_config(_provider(values))
    assert config is not None
    assert config.public_base_url.get_secret_value() == "https://media.example.test/pub"
    values = {**VALUES, "media_public_base_url": "https://media.example.test/"}
    _, config = load_bucket_config(_provider(values))
    assert config is not None and config.public_base_url.get_secret_value() == "https://media.example.test"


def test_config_never_shows_values():
    _, config = load_bucket_config(_provider(VALUES))
    assert config is not None
    shown = repr(config) + str(config) + repr(config.model_dump()) + config.model_dump_json()
    for value in VALUES.values():
        assert value not in shown
    assert all(isinstance(v, SecretStr) for v in config.model_dump().values())


def test_values_are_registered_for_redaction():
    redactor = Redactor()
    env = {SECRET_ENV_VARS[n]: v for n, v in VALUES.items()}  # type: ignore[index]
    provider = CredentialProvider(redactor, env_file=None, environ=env)
    load_bucket_config(provider)
    assert VALUES["s3_secret_access_key"] not in redactor.scrub(VALUES["s3_secret_access_key"])


def test_status_keys_exist_in_both_languages():
    for status in ("configured", "partial", "not_configured", "invalid_base_url"):
        key = BucketStatus(status=status, missing=()).key  # type: ignore[arg-type]
        assert MESSAGES[key]["en"] and MESSAGES[key]["pt-BR"]


def test_public_url_comes_from_the_base_never_the_endpoint():
    _, config = load_bucket_config(_provider(VALUES))
    assert config is not None
    url = public_url_for(config, "feedhelm/abc.mp4")
    assert url == "https://media.example.test/pub/feedhelm/abc.mp4"
    assert "store.example.test" not in url


def test_r2_dev_detection():
    for base, expected in (
        ("https://pub-0123.r2.dev", True),
        ("https://media.example.test", False),
        ("https://notr2.dev.example.test", False),
    ):
        _, config = load_bucket_config(_provider({**VALUES, "media_public_base_url": base}))
        assert config is not None and is_r2_dev_url(config) is expected
