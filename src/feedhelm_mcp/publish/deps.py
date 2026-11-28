"""Injected collaborators of the publish executor: no globals, every clock and sleeper is a parameter."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from feedhelm_mcp.publish.jobs import JobRecord, LazyPublishJobs
from feedhelm_mcp.publish.urls import Resolver
from feedhelm_mcp.safety.clock import WallClock


@dataclass(frozen=True)
class UploadResult:
    """What an upload leaves behind: the object key and a masked URL, never the full URL."""

    object_key: str
    public_url_masked: str


type Uploader = Callable[[JobRecord], Awaitable[UploadResult]]
type Cleanup = Callable[[JobRecord], Awaitable[None]]


@dataclass(frozen=True)
class PublishDeps:
    jobs: LazyPublishJobs
    clock: WallClock
    monotonic: Callable[[], float]
    sleep: Callable[[float], Awaitable[None]]
    resolver: Resolver
    uploader: Uploader | None = None
    cleanup: Cleanup | None = None
