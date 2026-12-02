"""Non-secret settings with explicit precedence and a per-field source report.

Precedence (highest first): CLI flags > environment variables > .env file > config.toml > defaults

Secrets never live here: there is no token field, and token-like keys in the
config file or in CLI overrides are rejected (the credential provider reads
tokens from env, keychain or .env). Error messages carry field names only.
"""

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    EnvSettingsSource,
    InitSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from feedhelm_mcp.config.capabilities import WriteCapability
from feedhelm_mcp.config.paths import resolve_config_file, resolve_env_file

ENV_PREFIX = "FEEDHELM_"
FORBIDDEN_SECRET_KEYS = frozenset(
    {
        "access_token",
        "token",
        "app_secret",
        "client_secret",
        # Bucket secrets: only the secret chain (env, keychain, .env) may carry them.
        "s3_access_key_id",
        "s3_secret_access_key",
        "s3_endpoint",
        "s3_bucket",
        "media_public_base_url",
    }
)
SourceName = Literal["cli", "env", "dotenv", "toml", "default"]

# Newest Graph version: https://developers.facebook.com/docs/graph-api/changelog
# (verified 2026-11-19, introduced 2026-11-04).
LATEST_KNOWN_GRAPH_VERSION: Final = "v27.0"

_HOSTNAME = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:\d{1,5})?$")


class ConfigError(ValueError):
    """Invalid configuration. Messages name fields and keys, never values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        extra="ignore",
        hide_input_in_errors=True,
        env_file=None,
        toml_file=None,
        case_sensitive=False,
    )

    graph_version: str = Field(default=LATEST_KNOWN_GRAPH_VERSION, pattern=r"^v\d+\.\d+$")
    graph_host: str = Field(default="graph.facebook.com", min_length=1)
    approval_mode: Literal["auto", "confirm"] = "auto"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    http_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    app_id: str | None = Field(default=None, pattern=r"^\d{1,32}$")
    ig_user_id: str | None = Field(default=None, pattern=r"^\d{1,32}$")
    language: Literal["auto", "en", "pt-BR"] = "auto"
    min_request_interval_seconds: float = Field(default=1.0, ge=0, le=60)
    write_capabilities: list[WriteCapability] = Field(default_factory=list)
    # Write safety: tunable caps, pacing, TTLs; not written by the wizard.
    # Human-paced defaults (2026-12). Each has a hard ceiling so no setting can make the tool reckless.
    write_cap_per_hour: int = Field(default=4, ge=1, le=30)
    write_cap_per_day: int = Field(default=12, ge=1, le=100)
    write_burst_max: int = Field(default=2, ge=1, le=50)
    write_burst_window_seconds: int = Field(default=900, ge=1)
    write_min_interval_seconds: float = Field(default=300, ge=0)
    # After a Meta block-style answer, every write stops for this long (hours, up to a week).
    meta_block_cooldown_hours: int = Field(default=24, ge=1, le=168)
    approval_ttl_seconds: int = Field(default=600, ge=1)
    idempotency_window_seconds: int = Field(default=3600, ge=1)
    audit_max_bytes: int = Field(default=1_000_000, ge=1)
    audit_keep_files: int = Field(default=5, ge=1)
    taint_window_seconds: int = Field(default=120, ge=1)
    # Engagement: safety margin before the 24 h reply window closes.
    dm_window_margin_seconds: int = Field(default=300, ge=0, le=3600)
    # Publishing. Bucket secrets are deliberately NOT fields (see FORBIDDEN_SECRET_KEYS).
    publish_first_poll_seconds: float = Field(default=3.0, ge=0, le=30)
    publish_poll_interval_seconds: float = Field(default=5.0, ge=1, le=60)
    # Kept below the ~60 s client timeout so a handler is never cancelled mid-publish.
    publish_inline_budget_seconds: float = Field(default=40.0, ge=0, le=55)
    publish_settle_seconds: float = Field(default=30.0, ge=0, le=300)
    media_delete_after_publish: bool = True
    media_key_prefix: str = Field(default="feedhelm", pattern=r"^[a-z0-9][a-z0-9-]{0,40}$")
    media_bucket_label: str = Field(
        default="your bucket", min_length=1, max_length=40, pattern=r"^[A-Za-z0-9 _.-]+$"
    )
    media_bucket_region: str = Field(default="auto", pattern=r"^[a-z0-9-]{1,32}$")
    s3_checksum_when_required: bool = True
    # Empty means the person's home directory, resolved at use time and never stored.
    local_media_dirs: list[Path] = Field(default_factory=list)
    reels_upload_route: Literal["bucket", "resumable"] = "bucket"
    experimental_resumable_upload: bool = False
    public_head_timeout_seconds: float = Field(default=10.0, ge=1, le=60)
    # Scheduling (experimental): time zone, late policy and runner pacing.
    timezone: str | None = None
    schedule_late_policy: Literal["publish_within_grace", "never_late"] = "publish_within_grace"
    schedule_grace_minutes: int = Field(default=120, ge=0, le=1440)
    schedule_on_time_seconds: int = Field(default=300, ge=0, le=3600)
    schedule_min_lead_seconds: int = Field(default=120, ge=0, le=3600)
    schedule_max_days_ahead: int = Field(default=60, ge=1, le=365)
    schedule_missed_keep_days: int = Field(default=7, ge=1, le=30)
    schedule_spool_max_mb: int = Field(default=2048, ge=1, le=20480)
    runner_max_per_tick: int = Field(default=1, ge=1, le=3)
    runner_gap_seconds: int = Field(default=180, ge=60, le=3600)
    runner_log_max_bytes: int = Field(default=1_048_576, ge=65536, le=104_857_600)
    write_lock_wait_seconds: int = Field(default=10, ge=0, le=30)
    # Comment autopilot (experimental, off until enabled at setup): pacing, age window, retention.
    autoreply_cap_per_hour: int = Field(default=2, ge=1, le=6)
    autoreply_cap_per_day: int = Field(default=8, ge=1, le=30)
    autoreply_min_interval_minutes: int = Field(default=10, ge=5, le=120)
    autoreply_per_user_per_day: int = Field(default=1, ge=1, le=5)
    # Per person: the code cuts these to hard ceilings (see autoreply/ceilings.py).
    autoreply_per_user_per_post: int = Field(default=1, ge=1, le=5)
    autoreply_per_user_per_week: int = Field(default=3, ge=1, le=14)
    autoreply_max_per_post: int = Field(default=5, ge=1, le=50)
    autoreply_thread_cooldown_hours: int = Field(default=24, ge=1, le=720)
    autoreply_max_age_hours: int = Field(default=24, ge=1, le=168)
    autoreply_poll_minutes: int = Field(default=15, ge=5, le=240)
    autoreply_max_media: int = Field(default=5, ge=1, le=10)
    autoreply_resolve_after_seconds: int = Field(default=120, ge=60, le=600)
    autoreply_unknown_after_seconds: int = Field(default=900, ge=300, le=3600)
    autoreply_retention_days: int = Field(default=14, ge=1, le=90)
    autoreply_row_keep_days: int = Field(default=30, ge=2, le=365)
    autoreply_max_rows: int = Field(default=2000, ge=100, le=100_000)
    # Tier 3 (AI drafts): a separate list, never part of WriteCapability.
    autoreply_capabilities: list[Literal["auto_reply_ai"]] = Field(default_factory=list)
    autoreply_ai_cap_per_hour: int = Field(default=1, ge=1, le=10)
    autoreply_ai_cap_per_day: int = Field(default=5, ge=1, le=40)
    autoreply_ai_min_interval_minutes: int = Field(default=30, ge=5, le=240)
    autoreply_ai_max_chars: int = Field(default=220, ge=40, le=300)
    autoreply_ai_command: list[str] | None = None

    @field_validator("write_capabilities")
    @classmethod
    def _dedupe_capabilities(cls, value: list[WriteCapability]) -> list[WriteCapability]:
        return list(dict.fromkeys(value))

    @field_validator("autoreply_capabilities")
    @classmethod
    def _dedupe_autoreply_capabilities(
        cls, value: list[Literal["auto_reply_ai"]]
    ) -> list[Literal["auto_reply_ai"]]:
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _autoreply_consistency(self) -> Self:
        # A pruned row must never be re-ingested while its comment is still answerable.
        if self.autoreply_row_keep_days * 24 <= self.autoreply_max_age_hours + 24:
            raise ValueError(
                "autoreply_row_keep_days must cover the answer window (autoreply_max_age_hours) plus a day"
            )
        if self.autoreply_retention_days > self.autoreply_row_keep_days:
            raise ValueError("autoreply_retention_days must not be longer than autoreply_row_keep_days")
        if (
            self.autoreply_ai_cap_per_hour > self.autoreply_cap_per_hour
            or self.autoreply_ai_cap_per_day > self.autoreply_cap_per_day
            or self.autoreply_ai_min_interval_minutes < self.autoreply_min_interval_minutes
        ):
            raise ValueError("autoreply_ai caps may not be looser than the rule caps")
        return self

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError("must be a known time zone name such as Europe/Lisbon") from None
        return value

    @field_validator("graph_host")
    @classmethod
    def _bare_hostname(cls, value: str) -> str:
        if not _HOSTNAME.match(value):
            raise ValueError("must be a bare hostname without scheme or path")
        return value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings, env_settings, dotenv_settings, TomlConfigSettingsSource(settings_cls))


@dataclass(frozen=True)
class LoadedSettings:
    settings: Settings
    config_file: Path
    config_file_found: bool
    env_file: Path | None
    env_file_found: bool
    field_sources: Mapping[str, SourceName]


def _reject_secret_keys(keys: Any, where: str) -> None:
    bad = sorted(str(k) for k in keys if str(k).lower() in FORBIDDEN_SECRET_KEYS)
    if bad:
        raise ConfigError(
            f"key {bad[0]!r} is not allowed in {where}: secrets are read only from "
            "the environment, the OS keychain or a .env file"
        )


def _read_toml_keys(path: Path) -> list[str]:
    if not path.is_file():
        return []
    try:
        with path.open("rb") as handle:
            return list(tomllib.load(handle))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"config file {path.name} is not valid TOML") from exc


def _format_validation_error(error: ValidationError) -> str:
    parts = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors(include_input=False)]
    return "invalid settings (" + "; ".join(parts) + ")"


def load_settings(
    *,
    config_file: Path | None = None,
    env_file: Path | None = None,
    overrides: Mapping[str, object] | None = None,
) -> LoadedSettings:
    """Resolve settings; `overrides` carries the CLI flags (None values are dropped)."""
    cfg_path = resolve_config_file(config_file)
    env_path = resolve_env_file(env_file)
    cli = {k: v for k, v in (overrides or {}).items() if v is not None}

    _reject_secret_keys(cli, "CLI overrides")
    _reject_secret_keys(_read_toml_keys(cfg_path), f"config file {cfg_path.name}")

    configured = SettingsConfigDict(toml_file=cfg_path, env_file=env_path)
    # Per-call subclass: the global Settings.model_config is never mutated.
    scoped = type("ScopedSettings", (Settings,), {"model_config": {**Settings.model_config, **configured}})

    try:
        settings = scoped(**cli)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(exc)) from None

    layers: list[tuple[SourceName, Mapping[str, Any]]] = [
        ("cli", InitSettingsSource(scoped, init_kwargs=cli)()),
        ("env", EnvSettingsSource(scoped)()),
        ("dotenv", DotEnvSettingsSource(scoped)()),
        ("toml", TomlConfigSettingsSource(scoped)()),
    ]
    sources: dict[str, SourceName] = {}
    for name in Settings.model_fields:
        sources[name] = next((layer for layer, data in layers if name in data), "default")

    return LoadedSettings(
        settings=settings,
        config_file=cfg_path,
        config_file_found=cfg_path.is_file(),
        env_file=env_path,
        env_file_found=env_path is not None and env_path.is_file(),
        field_sources=sources,
    )
