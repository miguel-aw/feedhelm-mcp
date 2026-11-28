"""The outside world of a local-file Reel, as injected callables (no globals, nothing imported lazily).

`store_factory` is only called when an upload or a delete actually happens, so listing tools and
dry runs never build a boto3 client. `head_transport` exists for tests; production leaves it None.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from feedhelm_mcp.publish.bucket import BucketConfig, BucketStatus
from feedhelm_mcp.publish.deps import Cleanup
from feedhelm_mcp.publish.jobs import JobRecord
from feedhelm_mcp.publish.object_store import ObjectStore
from feedhelm_mcp.safety.problems import SafetyProblem


@dataclass(frozen=True)
class FilePorts:
    load_bucket: Callable[[], tuple[BucketStatus, BucketConfig | None]]
    store_factory: Callable[[BucketConfig], ObjectStore]
    extra_installed: Callable[[], bool]
    home: Callable[[], Path]
    head_transport: httpx.AsyncBaseTransport | None = None


def build_cleanup(ports: FilePorts) -> Cleanup:
    """Delete the uploaded object of a verified job. Failures are reported by key, never retried."""

    async def cleanup(job: JobRecord) -> None:
        if job.object_key is None:
            return
        _, config = ports.load_bucket()
        if config is None:
            raise SafetyProblem("publish.bucket_delete_failed")
        await ports.store_factory(config).delete(job.object_key)

    return cleanup
