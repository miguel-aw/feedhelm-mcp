"""A bounded ISO-BMFF box walker: header reads and seeks only, hard caps, no file system access.

A hostile or broken file can only make the walker stop with `Mp4Invalid`: box count, nesting depth,
declared sizes and leaf reads are all capped, and the media payload (`mdat`) is skipped by seeking.
"""

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final, Protocol

MAX_BOXES: Final = 4096
MAX_DEPTH: Final = 8
MAX_LEAF_BYTES: Final = 16 * 1024
HEADER: Final = 8
LARGE_HEADER: Final = 16
KEY_NOT_MP4: Final = "publish.video_not_mp4"
KEY_NOT_VALID: Final = "publish.video_not_valid"
CONTAINERS: Final = frozenset({"moov", "trak", "mdia", "minf", "stbl", "edts", "mvex"})


class ByteSource(Protocol):
    def seek(self, offset: int, whence: int = 0) -> int: ...

    def read(self, size: int = -1) -> bytes: ...


class Mp4Invalid(Exception):
    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(key)


@dataclass(frozen=True)
class Box:
    kind: str
    payload: int  # offset of the first payload byte
    end: int  # offset just past the box


class BoxReader:
    def __init__(self, source: ByteSource, size: int) -> None:
        self._source = source
        self.size = size
        self._seen = 0

    def _read_at(self, offset: int, count: int) -> bytes:
        self._source.seek(offset)
        return self._source.read(count)

    def first_is_ftyp(self) -> bool:
        head = self._read_at(0, HEADER) if self.size >= HEADER else b""
        return len(head) == HEADER and head[4:8] == b"ftyp"

    def children(self, start: int, end: int, depth: int) -> Iterator[Box]:
        if depth > MAX_DEPTH:
            raise Mp4Invalid(KEY_NOT_VALID)
        pos = start
        while pos < end:
            box = self._header(pos, end)
            self._seen += 1
            if self._seen > MAX_BOXES:
                raise Mp4Invalid(KEY_NOT_VALID)
            yield box
            pos = box.end

    def _header(self, pos: int, end: int) -> Box:
        data = self._read_at(pos, HEADER)
        if len(data) < HEADER:
            raise Mp4Invalid(KEY_NOT_VALID)  # truncated header
        declared, raw_kind = struct.unpack(">I4s", data)
        header = HEADER
        if declared == 1:
            wide = self._read_at(pos + HEADER, HEADER)
            if len(wide) < HEADER:
                raise Mp4Invalid(KEY_NOT_VALID)
            (declared,) = struct.unpack(">Q", wide)
            header = LARGE_HEADER
        elif declared == 0:
            declared = end - pos  # extends to the end of the parent
        if declared < header or pos + declared > end:
            raise Mp4Invalid(KEY_NOT_VALID)
        return Box(raw_kind.decode("latin-1"), pos + header, pos + declared)

    def payload(self, box: Box, limit: int = MAX_LEAF_BYTES) -> bytes:
        return self._read_at(box.payload, max(0, min(box.end - box.payload, limit)))
