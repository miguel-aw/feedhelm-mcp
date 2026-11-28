"""Object store adapter: random keys, lazy boto3, no leaks of botocore error text."""

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.publish.bucket import BucketConfig
from feedhelm_mcp.publish.object_store import (
    Boto3ObjectStore,
    ObjectStore,
    content_type_for,
    new_object_key,
)
from feedhelm_mcp.safety.problems import SafetyProblem
from tests.fakes.object_store import FakeObjectStore

KEY_RE = re.compile(r"^[a-z0-9-]+/[0-9a-f]{32}\.(mp4|mov)$")
ENDPOINT = "https://acct.store.example.test"
BUCKET = "canary-bucket-name"
ACCESS = "AKIACANARY00000001"
SECRET = "SECRETCANARY00000002"


def _config() -> BucketConfig:
    return BucketConfig(
        access_key_id=SecretStr(ACCESS),
        secret_access_key=SecretStr(SECRET),
        endpoint=SecretStr(ENDPOINT),
        bucket=SecretStr(BUCKET),
        public_base_url=SecretStr("https://media.example.test"),
    )


def test_key_shape_and_uniqueness():
    keys = {new_object_key("feedhelm", ".mp4") for _ in range(1000)}
    assert len(keys) == 1000
    assert all(KEY_RE.match(k) for k in keys)
    assert new_object_key("p", ".mov").endswith(".mov")


def test_key_never_holds_local_name(tmp_path: Path):
    name = "my-secret-holiday-video"
    key = new_object_key("feedhelm", Path(name + ".mp4").suffix)
    assert name not in key and "holiday" not in key


def test_suffix_is_sanitised():
    key = new_object_key("feedhelm", ".MP4")
    assert key.endswith(".mp4")
    assert new_object_key("feedhelm", ".exe/../x").endswith(".mp4")


def test_content_types():
    assert content_type_for(is_mov=True) == "video/quicktime"
    assert content_type_for(is_mov=False) == "video/mp4"


def test_fake_store_satisfies_protocol_and_records(tmp_path: Path):
    store: ObjectStore = FakeObjectStore()
    assert isinstance(store, FakeObjectStore)
    video = tmp_path / "a.mp4"
    video.write_bytes(b"x" * 10)
    import asyncio

    asyncio.run(store.put_file(video, "p/k.mp4", "video/mp4"))
    asyncio.run(store.delete("p/k.mp4"))
    assert store.puts[0].size == 10 and store.deletes == ["p/k.mp4"]


def test_core_import_does_not_import_boto3():
    code = (
        "import sys; import feedhelm_mcp.publish.object_store; "
        "sys.exit(1 if 'boto3' in sys.modules or 'botocore' in sys.modules else 0)"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("FEEDHELM_")}
    proc = subprocess.run([sys.executable, "-c", code], env=env, check=False, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_missing_extra_gives_plain_problem(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(sys.modules, "boto3", None)
    with pytest.raises(SafetyProblem) as exc:
        Boto3ObjectStore(_config(), Settings())
    assert exc.value.key == "publish.s3_extra_missing"
    assert "s3 extra" in MESSAGES["publish.s3_extra_missing"]["en"]


class _CapturingBoto:
    """Wraps boto3.client to record its kwargs and hand back the real client for stubbing."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import boto3

        self.kwargs: dict[str, Any] = {}
        self.client: Any = None
        real = boto3.client

        def capture(*args: Any, **kwargs: Any) -> Any:
            self.kwargs = {"args": args, **kwargs}
            self.client = real(*args, **kwargs)
            return self.client

        monkeypatch.setattr(boto3, "client", capture)


def test_client_is_built_from_config_and_settings(monkeypatch: pytest.MonkeyPatch):
    cap = _CapturingBoto(monkeypatch)
    Boto3ObjectStore(_config(), Settings(media_bucket_region="auto"))
    assert cap.kwargs["args"] == ("s3",)
    assert cap.kwargs["endpoint_url"] == ENDPOINT
    assert cap.kwargs["region_name"] == "auto"
    assert cap.kwargs["aws_access_key_id"] == ACCESS
    assert cap.kwargs["aws_secret_access_key"] == SECRET
    cfg = cap.kwargs["config"]
    assert cfg.request_checksum_calculation == "when_required"
    assert cfg.response_checksum_validation == "when_required"


def test_checksum_setting_off_leaves_botocore_defaults(monkeypatch: pytest.MonkeyPatch):
    cap = _CapturingBoto(monkeypatch)
    Boto3ObjectStore(_config(), Settings(s3_checksum_when_required=False))
    assert cap.kwargs["config"].request_checksum_calculation != "when_required"


async def test_put_file_uploads_with_content_type(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from botocore.stub import ANY, Stubber

    cap = _CapturingBoto(monkeypatch)
    store = Boto3ObjectStore(_config(), Settings())
    video = tmp_path / "v.mp4"
    video.write_bytes(b"\x00" * 2048)
    with Stubber(cap.client) as stub:
        stub.add_response(
            "put_object",
            {},
            {"Bucket": BUCKET, "Key": "p/abc.mp4", "ContentType": "video/mp4", "Body": ANY},
        )
        await store.put_file(video, "p/abc.mp4", "video/mp4")
        stub.assert_no_pending_responses()


async def test_delete_calls_delete_object(monkeypatch: pytest.MonkeyPatch):
    from botocore.stub import Stubber

    cap = _CapturingBoto(monkeypatch)
    store = Boto3ObjectStore(_config(), Settings())
    with Stubber(cap.client) as stub:
        stub.add_response("delete_object", {}, {"Bucket": BUCKET, "Key": "p/abc.mp4"})
        await store.delete("p/abc.mp4")
        stub.assert_no_pending_responses()


async def test_botocore_errors_never_reach_the_caller(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from botocore.stub import Stubber

    cap = _CapturingBoto(monkeypatch)
    store = Boto3ObjectStore(_config(), Settings())
    video = tmp_path / "v.mp4"
    video.write_bytes(b"\x00" * 16)
    with Stubber(cap.client) as stub:
        stub.add_client_error("put_object", "AccessDenied", f"denied for {BUCKET} at {ENDPOINT}", 403)
        with pytest.raises(SafetyProblem) as put_exc:
            await store.put_file(video, "p/abc.mp4", "video/mp4")
        stub.add_client_error("delete_object", "AccessDenied", f"denied for {BUCKET} at {ENDPOINT}", 403)
        with pytest.raises(SafetyProblem) as del_exc:
            await store.delete("p/abc.mp4")
    assert put_exc.value.key == "publish.bucket_upload_failed"
    assert del_exc.value.key == "publish.bucket_delete_failed"
    for exc in (put_exc.value, del_exc.value):
        assert exc.__cause__ is None and exc.__suppress_context__ is True
        shown = repr(exc) + str(exc) + repr(dict(exc.fields))
        for secret in (BUCKET, ENDPOINT, ACCESS, SECRET):
            assert secret not in shown


async def test_missing_local_file_is_an_upload_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _CapturingBoto(monkeypatch)
    store = Boto3ObjectStore(_config(), Settings())
    with pytest.raises(SafetyProblem) as exc:
        await store.put_file(tmp_path / "gone.mp4", "p/abc.mp4", "video/mp4")
    assert exc.value.key == "publish.bucket_upload_failed"


def test_catalog_keys_exist_in_both_languages():
    for key in (
        "publish.s3_extra_missing",
        "publish.bucket_upload_failed",
        "publish.bucket_delete_failed",
    ):
        assert MESSAGES[key]["en"] and MESSAGES[key]["pt-BR"]


def test_mypy_override_for_boto():
    text = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    assert "ignore_missing_imports" in text and "botocore" in text
