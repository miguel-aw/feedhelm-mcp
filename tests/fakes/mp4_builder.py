"""Synthetic ISO-BMFF bytes for tests: boxes built at runtime, no binary fixture, nothing from a real file."""

import struct
from dataclasses import dataclass
from pathlib import Path


def box(kind: bytes, payload: bytes = b"") -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def big_box(kind: bytes, payload: bytes = b"") -> bytes:
    """A box that declares a 64-bit largesize."""
    return struct.pack(">I4sQ", 1, kind, 16 + len(payload)) + payload


def full(kind: bytes, payload: bytes, version: int = 0) -> bytes:
    return box(kind, bytes([version, 0, 0, 0]) + payload)


def ftyp(major: bytes = b"isom", compat: tuple[bytes, ...] = (b"isom", b"mp42")) -> bytes:
    return box(b"ftyp", major + struct.pack(">I", 512) + b"".join(compat))


def mvhd(timescale: int, duration: int, version: int = 0) -> bytes:
    if version == 1:
        return full(b"mvhd", struct.pack(">QQIQ", 0, 0, timescale, duration) + b"\x00" * 80, 1)
    return full(b"mvhd", struct.pack(">IIII", 0, 0, timescale, duration) + b"\x00" * 80)


def tkhd(width: int, height: int) -> bytes:
    body = struct.pack(">IIIII", 0, 0, 1, 0, 0) + b"\x00" * 8 + b"\x00" * 8 + b"\x00" * 36
    return full(b"tkhd", body + struct.pack(">II", width << 16, height << 16))


def mdhd(timescale: int, duration: int) -> bytes:
    return full(b"mdhd", struct.pack(">IIII", 0, 0, timescale, duration) + b"\x00\x00\x00\x00")


def hdlr(kind: bytes) -> bytes:
    return full(b"hdlr", b"\x00" * 4 + kind + b"\x00" * 12 + b"handler\x00")


def _video_entry(fourcc: bytes, width: int, height: int) -> bytes:
    body = (
        b"\x00" * 6 + struct.pack(">H", 1) + b"\x00" * 16 + struct.pack(">HH", width, height) + b"\x00" * 50
    )
    return box(fourcc, body)


def _esds(oti: int) -> bytes:
    decoder = bytes([0x04, 13, oti]) + b"\x15\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
    descriptor = bytes([0x03, len(decoder) + 3, 0, 1, 0]) + decoder
    return full(b"esds", descriptor)


def _audio_entry(fourcc: bytes, channels: int, rate: int, oti: int | None) -> bytes:
    body = b"\x00" * 6 + struct.pack(">H", 1) + b"\x00" * 8 + struct.pack(">HHHH", channels, 16, 0, 0)
    body += struct.pack(">I", (rate & 0xFFFF) << 16)  # the field cannot hold rates above 65535
    if oti is not None:
        body += _esds(oti)
    return box(fourcc, body)


def stsd(entry: bytes) -> bytes:
    return full(b"stsd", struct.pack(">I", 1) + entry)


def stts(sample_count: int, delta: int) -> bytes:
    return full(b"stts", struct.pack(">III", 1, sample_count, delta))


def elst(entries: int) -> bytes:
    rows = b"".join(struct.pack(">IiHH", 1000, 0, 1, 0) for _ in range(entries))
    return full(b"elst", struct.pack(">I", entries) + rows)


def _trak(
    width: int,
    height: int,
    handler: bytes,
    timescale: int,
    duration: int,
    entry: bytes,
    samples: int,
    delta: int,
    elst_entries: int,
) -> bytes:
    stbl = box(b"stbl", stsd(entry) + stts(samples, delta))
    minf = box(b"minf", stbl)
    mdia = box(b"mdia", mdhd(timescale, duration) + hdlr(handler) + minf)
    edts = box(b"edts", elst(elst_entries)) if elst_entries else b""
    return box(b"trak", tkhd(width, height) + edts + mdia)


@dataclass(frozen=True)
class Spec:
    brand: bytes = b"isom"
    moov_first: bool = True
    fragmented: bool = False
    video: bytes | None = b"avc1"
    audio: bytes | None = b"mp4a"
    audio_oti: int | None = 0x40
    width: int = 1080
    height: int = 1920
    fps: int = 30
    seconds: int = 10
    audio_rate: int = 44100
    channels: int = 2
    elst_entries: int = 0
    mvhd_version: int = 0
    big_mdat: bool = False
    mdat_len: int = 16


def moov_bytes(spec: Spec) -> bytes:
    parts = [mvhd(1000, spec.seconds * 1000, spec.mvhd_version)]
    if spec.video is not None:
        ticks = spec.fps * 1000
        parts.append(
            _trak(
                spec.width, spec.height, b"vide", ticks, spec.seconds * ticks,
                _video_entry(spec.video, spec.width, spec.height), spec.fps * spec.seconds, 1000,
                spec.elst_entries,
            )
        )  # fmt: skip
    if spec.audio is not None:
        rate = spec.audio_rate
        entry = _audio_entry(spec.audio, spec.channels, rate, spec.audio_oti)
        samples = spec.seconds * rate // 1024
        parts.append(_trak(0, 0, b"soun", rate, spec.seconds * rate, entry, samples, 1024, 0))
    if spec.fragmented:
        parts.append(box(b"mvex", b""))
    return box(b"moov", b"".join(parts))


def _mdat_header(spec: Spec) -> bytes:
    if spec.big_mdat:
        return struct.pack(">I4sQ", 1, b"mdat", 16 + spec.mdat_len)
    return struct.pack(">I4s", 8 + spec.mdat_len, b"mdat")


def build_mp4(spec: Spec = Spec()) -> bytes:
    head = ftyp(spec.brand)
    moov = moov_bytes(spec)
    mdat = _mdat_header(spec) + b"\x00" * spec.mdat_len
    tail = box(b"moof", b"") if spec.fragmented else b""
    return head + (moov + mdat if spec.moov_first else mdat + moov) + tail


def write_sparse(path: Path, spec: Spec) -> int:
    """Write a file whose mdat payload is a hole: only headers are real bytes. Returns the file size."""
    head, moov, header = ftyp(spec.brand), moov_bytes(spec), _mdat_header(spec)
    with path.open("wb") as handle:
        if spec.moov_first:
            handle.write(head + moov + header)
            handle.truncate(handle.tell() + spec.mdat_len)
        else:
            handle.write(head + header)
            handle.truncate(handle.tell() + spec.mdat_len)
            handle.seek(0, 2)
            handle.write(moov)
    return path.stat().st_size
