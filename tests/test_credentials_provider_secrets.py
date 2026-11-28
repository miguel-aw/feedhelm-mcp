"""App secret in the credential chain and source presence reporting."""

import keyring
import pytest
from pydantic import SecretStr

from feedhelm_mcp.credentials.provider import (
    ACCESS_TOKEN_ENV,
    APP_SECRET_ENV,
    KEYRING_SERVICE,
    SECRET_ENV_VARS,
    CredentialProvider,
    SecretPresence,
)
from feedhelm_mcp.redact.redactor import Redactor
from tests.fakes.keyring_memory import InMemoryKeyring


def _provider(*, env=None, env_file=None, redactor=None):
    return CredentialProvider(
        redactor or Redactor(), env_file=env_file, environ=env if env is not None else {}
    )


def _write_env(tmp_path, name, value):
    path = tmp_path / "t.env"
    path.write_text(f"{name}={value}\n", encoding="utf-8")
    return path


def _set_keyring(user, value):
    keyring.get_keyring().set_password(KEYRING_SERVICE, user, value)


def test_constants():
    assert APP_SECRET_ENV == "FEEDHELM_APP_SECRET"
    assert SECRET_ENV_VARS["app_secret"] == APP_SECRET_ENV
    assert SECRET_ENV_VARS["access_token"] == ACCESS_TOKEN_ENV


def test_app_secret_from_env(canary):
    lookup = _provider(env={APP_SECRET_ENV: canary}).get_secret("app_secret")
    assert lookup is not None
    assert lookup.source == "env"
    assert isinstance(lookup.value, SecretStr)
    assert lookup.value.get_secret_value() == canary


def test_app_secret_from_keyring_uses_its_own_user(canary):
    _set_keyring("app_secret", canary)
    lookup = _provider().get_secret("app_secret")
    assert lookup is not None and lookup.source == "keyring"
    assert lookup.value.get_secret_value() == canary


def test_app_secret_keyring_does_not_return_token_entry(canary):
    _set_keyring("access_token", canary)
    assert _provider().get_secret("app_secret") is None


def test_app_secret_from_dotenv(tmp_path, canary):
    lookup = _provider(env_file=_write_env(tmp_path, APP_SECRET_ENV, canary)).get_secret("app_secret")
    assert lookup is not None and lookup.source == "dotenv"
    assert lookup.value.get_secret_value() == canary


def test_app_secret_priority_and_stripping(tmp_path, canary):
    _set_keyring("app_secret", canary + "-key")
    env_file = _write_env(tmp_path, APP_SECRET_ENV, canary + "-file")
    got = _provider(env={APP_SECRET_ENV: f"  {canary}\n"}, env_file=env_file).get_secret("app_secret")
    assert got is not None and got.value.get_secret_value() == canary
    got2 = _provider(env_file=env_file).get_secret("app_secret")
    assert got2 is not None and got2.value.get_secret_value() == canary + "-key"


def test_app_secret_registers_with_redactor(canary):
    redactor = Redactor()
    _provider(env={APP_SECRET_ENV: canary}, redactor=redactor).get_secret("app_secret")
    assert canary not in redactor.scrub(f"x={canary}")


def test_get_secret_access_token_matches_get_token(canary):
    provider = _provider(env={ACCESS_TOKEN_ENV: canary})
    a, b = provider.get_secret("access_token"), provider.get_token()
    assert a is not None and b is not None
    assert a.source == b.source == "env"
    assert a.value.get_secret_value() == b.value.get_secret_value() == canary


def test_keyring_not_consulted_when_env_has_app_secret(canary):
    calls = []

    class Spy(InMemoryKeyring):
        def get_password(self, service, username):
            calls.append((service, username))
            return super().get_password(service, username)

    keyring.set_keyring(Spy())
    assert _provider(env={APP_SECRET_ENV: canary}).get_secret("app_secret") is not None
    assert calls == []


def test_unknown_secret_name_rejected():
    with pytest.raises(ValueError, match="unknown secret"):
        _provider().get_secret("nope")  # type: ignore[arg-type]


def test_presence_env_and_keyring(canary):
    _set_keyring("access_token", canary + "-k")
    pres = _provider(env={ACCESS_TOKEN_ENV: canary}).presence("access_token")
    assert pres == SecretPresence(env=True, keyring=True, dotenv=False)


def test_presence_dotenv_only(tmp_path, canary):
    pres = _provider(env_file=_write_env(tmp_path, APP_SECRET_ENV, canary)).presence("app_secret")
    assert pres == SecretPresence(env=False, keyring=False, dotenv=True)


def test_presence_keyring_unavailable_is_none():
    import keyring.backends.fail

    keyring.set_keyring(keyring.backends.fail.Keyring())
    pres = _provider().presence("access_token")
    assert pres.keyring is None


def test_presence_nothing_anywhere():
    assert _provider().presence("app_secret") == SecretPresence(env=False, keyring=False, dotenv=False)


def test_presence_registers_values_and_hides_them(tmp_path, canary):
    redactor = Redactor()
    _set_keyring("app_secret", canary + "-k")
    env_file = _write_env(tmp_path, APP_SECRET_ENV, canary + "-f")
    pres = _provider(env={APP_SECRET_ENV: canary + "-e"}, env_file=env_file, redactor=redactor).presence(
        "app_secret"
    )
    for suffix in ("-e", "-k", "-f"):
        assert canary + suffix not in redactor.scrub(canary + suffix)
        assert canary not in repr(pres)
    assert canary not in pres.model_dump_json()


def test_presence_unknown_name_rejected():
    with pytest.raises(ValueError, match="unknown secret"):
        _provider().presence("nope")  # type: ignore[arg-type]


BUCKET_SECRETS = {
    "s3_access_key_id": "FEEDHELM_S3_ACCESS_KEY_ID",
    "s3_secret_access_key": "FEEDHELM_S3_SECRET_ACCESS_KEY",
    "s3_endpoint": "FEEDHELM_S3_ENDPOINT",
    "s3_bucket": "FEEDHELM_S3_BUCKET",
    "media_public_base_url": "FEEDHELM_MEDIA_PUBLIC_BASE_URL",
}


def test_bucket_env_var_names():
    for name, var in BUCKET_SECRETS.items():
        assert SECRET_ENV_VARS[name] == var


@pytest.mark.parametrize("name", sorted(BUCKET_SECRETS))
def test_bucket_secret_resolves_env_keyring_dotenv_in_order(tmp_path, canary, name):
    var = BUCKET_SECRETS[name]
    _set_keyring(name, canary + "-key")
    env_file = _write_env(tmp_path, var, canary + "-file")
    from_env = _provider(env={var: canary}, env_file=env_file).get_secret(name)
    assert from_env is not None and from_env.source == "env"
    assert from_env.value.get_secret_value() == canary
    from_key = _provider(env_file=env_file).get_secret(name)
    assert from_key is not None and from_key.source == "keyring"
    assert from_key.value.get_secret_value() == canary + "-key"
    keyring.get_keyring().delete_password(KEYRING_SERVICE, name)
    from_file = _provider(env_file=env_file).get_secret(name)
    assert from_file is not None and from_file.source == "dotenv"


@pytest.mark.parametrize("name", sorted(BUCKET_SECRETS))
def test_bucket_secret_is_registered_for_redaction(canary, name):
    redactor = Redactor()
    _provider(env={BUCKET_SECRETS[name]: canary}, redactor=redactor).get_secret(name)
    assert canary not in redactor.scrub(f"x={canary}")


@pytest.mark.parametrize("name", sorted(BUCKET_SECRETS))
def test_bucket_presence_reports_sources_only(tmp_path, canary, name):
    _set_keyring(name, canary)
    presence = _provider(env={BUCKET_SECRETS[name]: canary}).presence(name)
    assert presence.env is True and presence.keyring is True and presence.dotenv is False
    assert canary not in repr(presence)


def test_bucket_names_do_not_cross_read(canary):
    got = _provider(env={BUCKET_SECRETS["s3_bucket"]: canary}).get_secret("s3_endpoint")
    assert got is None
