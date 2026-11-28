"""Secret provider chain (token, app secret, bucket values): env, keychain (optional extra), .env."""

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Final, Literal

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, SecretStr

from feedhelm_mcp.redact.redactor import Redactor

ACCESS_TOKEN_ENV = "FEEDHELM_ACCESS_TOKEN"  # noqa: S105 - env var name, not a secret
APP_SECRET_ENV = "FEEDHELM_APP_SECRET"  # noqa: S105 - env var name, not a secret
KEYRING_SERVICE = "feedhelm"
KEYRING_USERNAME = "access_token"

type SecretName = Literal[
    "access_token",
    "app_secret",
    "s3_access_key_id",
    "s3_secret_access_key",
    "s3_endpoint",
    "s3_bucket",
    "media_public_base_url",
]
SECRET_ENV_VARS: Final[Mapping[SecretName, str]] = {
    "access_token": ACCESS_TOKEN_ENV,
    "app_secret": APP_SECRET_ENV,
    "s3_access_key_id": "FEEDHELM_S3_ACCESS_KEY_ID",
    "s3_secret_access_key": "FEEDHELM_S3_SECRET_ACCESS_KEY",
    "s3_endpoint": "FEEDHELM_S3_ENDPOINT",
    "s3_bucket": "FEEDHELM_S3_BUCKET",
    "media_public_base_url": "FEEDHELM_MEDIA_PUBLIC_BASE_URL",
}

type TokenSource = Literal["env", "keyring", "dotenv"]
type KeyringStatus = Literal["available", "not_installed", "no_backend", "error", "not_checked"]

_log = logging.getLogger(__name__)


class TokenLookup(BaseModel):
    """A found token and where it came from; the value is a SecretStr."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    value: SecretStr
    source: TokenSource


class SecretPresence(BaseModel):
    """Which sources hold a value for a secret; never the value. keyring None = unavailable."""

    model_config = ConfigDict(frozen=True)

    env: bool
    keyring: bool | None
    dotenv: bool


def _check_name(name: str) -> SecretName:
    if name not in SECRET_ENV_VARS:
        raise ValueError(f"unknown secret name: {name!r}")
    return name  # type: ignore[return-value]


def _clean(raw: str | None) -> str | None:
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


class CredentialProvider:
    """Resolves the token; first non-empty hit wins and is registered for redaction."""

    def __init__(
        self,
        redactor: Redactor,
        *,
        env_file: Path | None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._redactor = redactor
        self._env_file = env_file
        self._environ: Mapping[str, str] = os.environ if environ is None else environ
        self.keyring_status: KeyringStatus = "not_checked"

    def get_token(self) -> TokenLookup | None:
        return self.get_secret("access_token")

    def get_secret(self, name: SecretName) -> TokenLookup | None:
        _check_name(name)
        self.keyring_status = "not_checked"
        for source, reader in (
            ("env", self._from_env),
            ("keyring", self._from_keyring),
            ("dotenv", self._from_dotenv),
        ):
            raw = _clean(reader(name))
            if raw is not None:
                self._redactor.register(raw)
                _log.debug("%s found in %s", name, source)
                return TokenLookup(value=SecretStr(raw), source=source)  # type: ignore[arg-type]
        return None

    def presence(self, name: SecretName) -> SecretPresence:
        """Report which sources hold a value. May consult the keychain even when env is set,
        so it is meant for person-run commands only. Every value found is registered."""
        _check_name(name)
        self.keyring_status = "not_checked"
        env = _clean(self._from_env(name))
        keyring_value = _clean(self._from_keyring(name))
        dotenv = _clean(self._from_dotenv(name))
        for found in (env, keyring_value, dotenv):
            if found is not None:
                self._redactor.register(found)
        keyring_state: bool | None = keyring_value is not None
        if self.keyring_status in ("not_installed", "no_backend", "error"):
            keyring_state = None
        return SecretPresence(env=env is not None, keyring=keyring_state, dotenv=dotenv is not None)

    def _from_env(self, name: SecretName) -> str | None:
        return self._environ.get(SECRET_ENV_VARS[name])

    def _from_keyring(self, name: SecretName) -> str | None:
        try:
            import keyring
        except ImportError:
            self.keyring_status = "not_installed"
            return None
        # Imported here (not at module top) so keyring.errors needs no second import path.
        from keyring.errors import KeyringError, NoKeyringError

        try:
            value = keyring.get_password(KEYRING_SERVICE, name)
        except NoKeyringError:
            self.keyring_status = "no_backend"
            _log.warning("keychain unavailable: %s", self.keyring_status)
            return None
        except KeyringError:
            self.keyring_status = "error"
            _log.warning("keychain unavailable: %s", self.keyring_status)
            return None
        self.keyring_status = "available"
        return value

    def _from_dotenv(self, name: SecretName) -> str | None:
        if self._env_file is None or not self._env_file.is_file():
            return None
        return dotenv_values(self._env_file).get(SECRET_ENV_VARS[name])
