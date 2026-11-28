"""A hand-written ObjectStore for tests: records puts and deletes, can be told to fail."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from feedhelm_mcp.safety.problems import SafetyProblem


@dataclass
class PutRecord:
    key: str
    content_type: str
    size: int


@dataclass
class FakeObjectStore:
    fail_put: bool = False
    fail_delete: bool = False
    puts: list[PutRecord] = field(default_factory=list)
    deletes: list[str] = field(default_factory=list)
    delete_calls: int = 0
    on_delete: Callable[[str], None] | None = None  # lets a test inspect state at delete time

    async def put_file(self, path: Path, key: str, content_type: str) -> None:
        if self.fail_put:
            raise SafetyProblem("publish.bucket_upload_failed")
        self.puts.append(
            PutRecord(key=key, content_type=content_type, size=(await asyncio.to_thread(path.stat)).st_size)
        )

    async def delete(self, key: str) -> None:
        self.delete_calls += 1
        if self.on_delete is not None:
            self.on_delete(key)
        if self.fail_delete:
            raise SafetyProblem("publish.bucket_delete_failed")
        self.deletes.append(key)
