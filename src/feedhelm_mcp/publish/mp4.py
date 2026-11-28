"""Plain facts about a local MP4/MOV, from box headers only. Pure: the caller opens the file.

The facts feed `video_check`, which compares them with the Reels limits table. Nothing here
decodes video, so scan type, GOP structure and chroma are not known; the check says so.
"""

import struct
from dataclasses import dataclass, field
from typing import Final

from feedhelm_mcp.publish.mp4_boxes import (
    CONTAINERS,
    KEY_NOT_MP4,
    KEY_NOT_VALID,
    Box,
    BoxReader,
    ByteSource,
    Mp4Invalid,
)

MOV_BRAND: Final = "qt"
H264: Final = frozenset({"avc1", "avc3"})
HEVC: Final = frozenset({"hvc1", "hev1"})
AAC_OTI: Final = frozenset({0x40, 0x66, 0x67, 0x68})
MP3_OTI: Final = frozenset({0x6B, 0x69})
MAX_STTS_ENTRIES: Final = 1024
AUDIO_PAYLOAD_SKIP: Final = 28  # bytes of an audio sample entry before its child boxes


@dataclass(frozen=True)
class VideoFacts:
    brand: str
    is_mov: bool
    moov_first: bool
    fragmented: bool
    duration_s: float | None
    width: int | None
    height: int | None
    fps: float | None
    video_codec: str | None
    audio_codec: str | None
    audio_khz: float | None
    audio_channels: int | None
    edit_list_entries: int
    bitrate_mbps: float | None


@dataclass(frozen=True)
class Mp4Problem:
    key: str


@dataclass
class _Track:
    handler: str = ""
    width: int | None = None
    height: int | None = None
    timescale: int = 0
    duration: int = 0
    samples: int = 0
    codec: str = ""
    channels: int | None = None
    rate: float | None = None
    oti: int | None = None
    elst: int = 0


@dataclass
class _Movie:
    timescale: int = 0
    duration: int = 0
    fragmented: bool = False
    tracks: list[_Track] = field(default_factory=list)


def _u32(data: bytes, offset: int) -> int:
    return int(struct.unpack_from(">I", data, offset)[0])


def _u64(data: bytes, offset: int) -> int:
    return int(struct.unpack_from(">Q", data, offset)[0])


def _versioned(data: bytes, v0: int, v1: int) -> int:
    return v1 if data[0] == 1 else v0


def _mvhd(data: bytes, movie: _Movie) -> None:
    if data[0] == 1:
        movie.timescale, movie.duration = _u32(data, 20), _u64(data, 24)
    else:
        movie.timescale, movie.duration = _u32(data, 12), _u32(data, 16)


def _tkhd(data: bytes, track: _Track) -> None:
    base = _versioned(data, 76, 88)
    track.width, track.height = _u32(data, base) >> 16, _u32(data, base + 4) >> 16


def _mdhd(data: bytes, track: _Track) -> None:
    if data[0] == 1:
        track.timescale, track.duration = _u32(data, 20), _u64(data, 24)
    else:
        track.timescale, track.duration = _u32(data, 12), _u32(data, 16)


def _hdlr(data: bytes, track: _Track) -> None:
    track.handler = data[8:12].decode("latin-1")


def _stts(data: bytes, track: _Track) -> None:
    count = min(_u32(data, 4), MAX_STTS_ENTRIES, (len(data) - 8) // 8)
    track.samples = sum(_u32(data, 8 + 8 * i) for i in range(count))


def _esds_oti(data: bytes) -> int | None:
    """objectTypeIndication from the ES descriptor chain (tags 0x03 then 0x04), or None."""
    pos = 4  # version and flags
    for expected in (0x03, 0x04):
        if pos >= len(data) or data[pos] != expected:
            return None
        pos += 1
        while pos < len(data) and data[pos] & 0x80:  # variable-length size
            pos += 1
        pos += 1
        if expected == 0x03:
            pos += 3  # ES_ID and flags
    return data[pos] if pos < len(data) else None


def _stsd(reader: BoxReader, box: Box, track: _Track) -> None:
    entries = list(reader.children(box.payload + 8, box.end, 4))
    if not entries:
        return
    entry = entries[0]
    track.codec = entry.kind
    body = reader.payload(entry)
    if track.handler == "soun" and len(body) >= 28:
        track.channels = struct.unpack_from(">H", body, 16)[0]
        track.rate = _u32(body, 24) / 65536
        for child in reader.children(entry.payload + AUDIO_PAYLOAD_SKIP, entry.end, 5):
            if child.kind == "esds":
                track.oti = _esds_oti(reader.payload(child))


def _leaf(reader: BoxReader, box: Box, track: _Track) -> None:
    data = reader.payload(box)
    handlers = {"tkhd": _tkhd, "mdhd": _mdhd, "hdlr": _hdlr, "stts": _stts}
    if box.kind in handlers and len(data) >= 8:
        handlers[box.kind](data, track)
    elif box.kind == "elst" and len(data) >= 8:
        track.elst = _u32(data, 4)


def _walk_track(reader: BoxReader, start: int, end: int, depth: int, track: _Track) -> None:
    for box in reader.children(start, end, depth):
        if box.kind in CONTAINERS:
            _walk_track(reader, box.payload, box.end, depth + 1, track)
        elif box.kind == "stsd":
            _stsd(reader, box, track)
        else:
            _leaf(reader, box, track)


def _walk_moov(reader: BoxReader, box: Box, movie: _Movie) -> None:
    for child in reader.children(box.payload, box.end, 1):
        if child.kind == "mvhd":
            data = reader.payload(child)
            if len(data) >= 20:
                _mvhd(data, movie)
        elif child.kind == "mvex":
            movie.fragmented = True
        elif child.kind == "trak":
            track = _Track()
            _walk_track(reader, child.payload, child.end, 2, track)
            movie.tracks.append(track)


def _video_codec(codec: str) -> str:
    if codec in H264:
        return "h264"
    return "hevc" if codec in HEVC else codec.strip().lower()


def _audio_codec(track: _Track) -> str:
    if track.codec == "mp4a":
        return "mp3" if track.oti in MP3_OTI else "aac"
    return "mp3" if track.codec == ".mp3" else track.codec.strip().lower()


def _fps(track: _Track) -> float | None:
    if not (track.samples and track.duration and track.timescale):
        return None
    return round(track.samples / (track.duration / track.timescale), 2)


def _audio_khz(audio: _Track | None) -> float | None:
    """The media timescale of an audio track is its sample rate (the 16.16 entry field saturates)."""
    if audio is None:
        return None
    hertz = audio.timescale or audio.rate
    return None if not hertz else round(hertz / 1000, 3)


def _facts(brand: str, moov_first: bool, movie: _Movie, fragmented: bool, size: int) -> VideoFacts:
    video = next((t for t in movie.tracks if t.handler == "vide"), None)
    audio = next((t for t in movie.tracks if t.handler == "soun"), None)
    duration = movie.duration / movie.timescale if movie.timescale and movie.duration else None
    return VideoFacts(
        brand=brand,
        is_mov=brand == MOV_BRAND,
        moov_first=moov_first,
        fragmented=fragmented or movie.fragmented,
        duration_s=duration,
        width=None if video is None else video.width,
        height=None if video is None else video.height,
        fps=None if video is None else _fps(video),
        video_codec=None if video is None else _video_codec(video.codec),
        audio_codec=None if audio is None else _audio_codec(audio),
        audio_khz=_audio_khz(audio),
        audio_channels=None if audio is None else audio.channels,
        edit_list_entries=max((t.elst for t in movie.tracks), default=0),
        bitrate_mbps=None if not duration else size * 8 / duration / 1e6,
    )


def _inspect(reader: BoxReader) -> VideoFacts:
    brand, moov_at, mdat_at = "", None, None
    fragmented, movie = False, _Movie()
    for box in reader.children(0, reader.size, 0):
        if box.kind == "ftyp":
            brand = reader.payload(box, 64)[:4].decode("latin-1").strip()
        elif box.kind == "moov" and moov_at is None:
            moov_at = box.payload
            _walk_moov(reader, box, movie)
        elif box.kind == "mdat" and mdat_at is None:
            mdat_at = box.payload
        elif box.kind == "moof":
            fragmented = True
    if moov_at is None:
        raise Mp4Invalid(KEY_NOT_VALID)
    moov_first = mdat_at is None or moov_at < mdat_at
    return _facts(brand, moov_first, movie, fragmented, reader.size)


def inspect_mp4(source: ByteSource, size: int) -> VideoFacts | Mp4Problem:
    reader = BoxReader(source, size)
    if not reader.first_is_ftyp():
        return Mp4Problem(KEY_NOT_MP4)
    try:
        return _inspect(reader)
    except (Mp4Invalid, struct.error, IndexError):
        return Mp4Problem(KEY_NOT_VALID)
