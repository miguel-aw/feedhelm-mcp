"""Publish settings (Phase 6): safe defaults, hard bounds, secrets refused in non-secret config."""

from pathlib import Path

import pytest

from feedhelm_mcp.config.settings import ConfigError, Settings, load_settings

DEFAULTS = {
    "publish_first_poll_seconds": 3.0,
    "publish_poll_interval_seconds": 5.0,
    "publish_inline_budget_seconds": 40.0,
    "publish_settle_seconds": 30.0,
    "media_delete_after_publish": True,
    "media_key_prefix": "feedhelm",
    "media_bucket_label": "your bucket",
    "media_bucket_region": "auto",
    "s3_checksum_when_required": True,
    "local_media_dirs": [],
    "reels_upload_route": "bucket",
    "experimental_resumable_upload": False,
    "public_head_timeout_seconds": 10.0,
}


def _files(tmp_path: Path) -> dict[str, Path]:
    return {"config_file": tmp_path / "none.toml", "env_file": tmp_path / "none.env"}


def test_defaults(tmp_path: Path) -> None:
    s = load_settings(**_files(tmp_path)).settings
    for name, value in DEFAULTS.items():
        assert getattr(s, name) == value, name


def test_route_b_is_off_by_default_and_route_alone_does_not_enable_it(tmp_path: Path) -> None:
    s = load_settings(overrides={"reels_upload_route": "resumable"}, **_files(tmp_path)).settings
    assert s.reels_upload_route == "resumable" and s.experimental_resumable_upload is False
    assert load_settings(**_files(tmp_path)).settings.reels_upload_route == "bucket"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("publish_first_poll_seconds", -1),
        ("publish_first_poll_seconds", 31),
        ("publish_poll_interval_seconds", 0.5),
        ("publish_poll_interval_seconds", 61),
        ("publish_inline_budget_seconds", -1),
        ("publish_inline_budget_seconds", 56),
        ("publish_settle_seconds", -1),
        ("publish_settle_seconds", 301),
        ("media_key_prefix", "Bad Prefix"),
        ("media_key_prefix", "-leading"),
        ("media_key_prefix", "a" * 42),
        ("media_bucket_label", ""),
        ("media_bucket_label", "x" * 41),
        ("media_bucket_label", "bad/label"),
        ("media_bucket_region", "US_EAST"),
        ("media_bucket_region", ""),
        ("reels_upload_route", "ftp"),
        ("public_head_timeout_seconds", 0),
        ("public_head_timeout_seconds", 61),
    ],
)
def test_out_of_range_names_the_field_not_the_value(name: str, value: object, tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as info:
        load_settings(overrides={name: value}, **_files(tmp_path))
    assert name in str(info.value)


@pytest.mark.parametrize(
    "key", ["s3_access_key_id", "s3_secret_access_key", "s3_endpoint", "s3_bucket", "media_public_base_url"]
)
def test_bucket_secrets_refused_in_toml(key: str, tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text(f'{key} = "do-not-leak-value"\n')
    with pytest.raises(ConfigError) as info:
        load_settings(config_file=toml, env_file=tmp_path / "x.env")
    assert key in str(info.value) and "do-not-leak-value" not in str(info.value)
    assert "secrets" in str(info.value)


@pytest.mark.parametrize("key", ["s3_secret_access_key", "s3_bucket", "media_public_base_url"])
def test_bucket_secrets_refused_in_cli_overrides(key: str, tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as info:
        load_settings(overrides={key: "do-not-leak-value"}, **_files(tmp_path))
    assert key in str(info.value) and "do-not-leak-value" not in str(info.value)


def test_secret_env_var_is_ignored_and_has_no_field(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEEDHELM_S3_SECRET_ACCESS_KEY", "do-not-leak-value")
    loaded = load_settings(**_files(tmp_path))
    assert not any(
        n.startswith(("s3_secret", "s3_access", "s3_bucket", "s3_endpoint")) for n in Settings.model_fields
    )
    assert "media_public_base_url" not in Settings.model_fields
    assert "do-not-leak-value" not in repr(loaded.settings) + repr(dict(loaded.field_sources))
