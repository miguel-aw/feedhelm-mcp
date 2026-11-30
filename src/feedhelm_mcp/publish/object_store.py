"""Uploads to the person's own S3-compatible bucket behind a small protocol.

Production uses boto3 from the optional `s3` extra, imported lazily inside the adapter so the
core never needs it. Error text from botocore can name the endpoint or bucket, so every failure
is mapped to a catalog key and raised from None.
"""

import asyncio
import secrets
from pathlib import Path
from typing import Any, Final, Protocol

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.bucket import BucketConfig
from feedhelm_mcp.safety.problems import SafetyProblem

_MIB: Final = 1024**2
MULTIPART_THRESHOLD: Final = 64 * _MIB
_SUFFIXES: Final = (".mp4", ".mov", ".jpg")
IMAGE_CONTENT_TYPE: Final = "image/jpeg"


class ObjectStore(Protocol):
    async def put_file(self, path: Path, key: str, content_type: str) -> None: ...

    async def delete(self, key: str) -> None: ...


def new_object_key(prefix: str, suffix: str) -> str:
    """prefix/<128-bit random hex><.mp4|.mov|.jpg>; the local file name never appears."""
    ext = suffix.lower() if suffix.lower() in _SUFFIXES else ".mp4"
    return f"{prefix}/{secrets.token_hex(16)}{ext}"


def content_type_for(*, is_mov: bool) -> str:
    return "video/quicktime" if is_mov else "video/mp4"


class Boto3ObjectStore:
    """boto3 adapter. The client is sync, so calls run on a worker thread."""

    def __init__(self, config: BucketConfig, settings: Settings) -> None:
        try:
            import boto3
            import boto3.exceptions
            import botocore.exceptions
            from boto3.s3.transfer import TransferConfig
            from botocore.config import Config
        except ImportError:
            raise SafetyProblem("publish.s3_extra_missing") from None
        options: dict[str, Any] = {}
        if settings.s3_checksum_when_required:
            options = {
                "request_checksum_calculation": "when_required",
                "response_checksum_validation": "when_required",
            }
        self._bucket = config.bucket.get_secret_value()
        self._client: Any = boto3.client(
            "s3",
            endpoint_url=config.endpoint.get_secret_value(),
            region_name=settings.media_bucket_region,
            aws_access_key_id=config.access_key_id.get_secret_value(),
            aws_secret_access_key=config.secret_access_key.get_secret_value(),
            config=Config(**options),
        )
        self._transfer = TransferConfig(use_threads=False, multipart_threshold=MULTIPART_THRESHOLD)
        self._errors: tuple[type[BaseException], ...] = (
            botocore.exceptions.BotoCoreError,
            botocore.exceptions.ClientError,
            boto3.exceptions.Boto3Error,
            OSError,
        )

    async def put_file(self, path: Path, key: str, content_type: str) -> None:
        def upload() -> None:
            self._client.upload_file(
                str(path),
                self._bucket,
                key,
                ExtraArgs={"ContentType": content_type},
                Config=self._transfer,
            )

        try:
            await asyncio.to_thread(upload)
        except self._errors:
            raise SafetyProblem("publish.bucket_upload_failed") from None

    async def delete(self, key: str) -> None:
        try:
            await asyncio.to_thread(self._client.delete_object, Bucket=self._bucket, Key=key)
        except self._errors:
            raise SafetyProblem("publish.bucket_delete_failed") from None
