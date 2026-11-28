"""Typed Graph response models. None has a field able to hold a credential.

Shapes follow Meta's documented responses for debug_token, the IG user node and
content_publishing_limit. Unknown keys are ignored so new Meta fields never break parsing.
"""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class TokenInfoError(_Model):
    code: int | None = None
    subcode: int | None = None
    message: str | None = None


class GranularScope(_Model):
    scope: str
    target_ids: list[str] = Field(default_factory=list)


class TokenInfo(_Model):
    """What debug_token reports about a token: validity, expiry, scopes, app. No token value."""

    is_valid: bool = False
    type: str | None = None
    app_id: str | None = None
    application: str | None = None
    expires_at: int | None = None
    data_access_expires_at: int | None = None
    issued_at: int | None = None
    scopes: list[str] = Field(default_factory=list)
    granular_scopes: list[GranularScope] = Field(default_factory=list)
    user_id: str | None = None
    error: TokenInfoError | None = None


class IgAccount(_Model):
    id: str
    username: str | None = None
    media_count: int | None = None


class PublishingLimit(_Model):
    quota_usage: int | None = None
    quota_total: int | None = None
    quota_duration: int | None = None

    @classmethod
    def from_response(cls, data: Mapping[str, Any]) -> "PublishingLimit":
        rows = data.get("data")
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return cls()
        row = rows[0]
        config = row.get("config")
        config = config if isinstance(config, dict) else {}
        return cls(
            quota_usage=row.get("quota_usage"),
            quota_total=config.get("quota_total"),
            quota_duration=config.get("quota_duration"),
        )
