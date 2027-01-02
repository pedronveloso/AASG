"""WebP output through libwebp's command line tools.

FFmpeg builds often lack a WebP encoder (Homebrew's is one), and older ones cannot read
animated WebP, so AASG writes WebP with ``cwebp`` and ``img2webp`` and reads it itself.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator, Sequence
from pathlib import Path

CWEBP = "cwebp"
IMG2WEBP = "img2webp"


def still_command(source: Path, output: Path, *, quality: int) -> list[str]:
    return [
        CWEBP,
        "-quiet",
        "-q",
        str(quality),
        "-alpha_q",
        "100",
        str(source),
        "-o",
        str(output),
    ]


def animation_command(
    frames: Sequence[str], output: Path, *, frame_rate: int, quality: int
) -> list[str]:
    """Build an img2webp call that plays ``frames`` once per ``1/frame_rate`` seconds, looping."""
    command = [IMG2WEBP, "-loop", "0"]
    for index, frame in enumerate(frames):
        # Whole milliseconds per frame, rounded on the running total so that no drift builds up.
        duration = round((index + 1) * 1000 / frame_rate) - round(index * 1000 / frame_rate)
        command.extend(["-d", str(max(1, duration))])
        if index == 0:
            command.extend(["-lossy", "-q", str(quality)])
        command.append(frame)
    command.extend(["-o", str(output)])
    return command


def ensure_animated(path: Path, *, milliseconds: int) -> None:
    """Rewrite a still WebP as a one-frame animation that lasts ``milliseconds``."""
    width, height, duration = read_webp(path)
    if duration is not None:
        return
    chunks = {tag: body for tag, body in _chunks(path.read_bytes())}
    frame = b"".join(
        _chunk(tag, chunks[tag]) for tag in (b"ALPH", b"VP8 ", b"VP8L") if tag in chunks
    )
    has_alpha = b"ALPH" in chunks or (b"VP8L" in chunks and bool(chunks[b"VP8L"][4] & 0x10))
    flags = 0x02 | (0x10 if has_alpha else 0)
    canvas = _int24(width - 1) + _int24(height - 1)
    body = (
        _chunk(b"VP8X", bytes([flags, 0, 0, 0]) + canvas)
        # Transparent background, and loop forever.
        + _chunk(b"ANIM", bytes(6))
        # At the origin, replacing whatever was there.
        + _chunk(b"ANMF", bytes(6) + canvas + _int24(milliseconds) + b"\x02" + frame)
    )
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body)


def read_webp(path: Path) -> tuple[int, int, float | None]:
    """Return the width, height, and animation length in seconds of a WebP file.

    Raises ``ValueError`` when the file is not a readable WebP.
    """
    data = path.read_bytes()
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("not a WebP file")
    size: tuple[int, int] | None = None
    milliseconds = 0
    for tag, body in _chunks(data):
        length = len(body)
        if tag == b"VP8X" and length >= 10:
            size = (_uint24(body, 4) + 1, _uint24(body, 7) + 1)
        elif tag == b"VP8 " and size is None and length >= 10:
            width, height = struct.unpack_from("<HH", body, 6)
            size = (width & 0x3FFF, height & 0x3FFF)
        elif tag == b"VP8L" and size is None and length >= 5:
            bits = struct.unpack_from("<I", body, 1)[0]
            size = ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
        elif tag == b"ANMF" and length >= 16:
            milliseconds += _uint24(body, 12)
    if size is None:
        raise ValueError("WebP file has no image")
    duration = milliseconds / 1000 if milliseconds else None
    return size[0], size[1], duration


def _chunks(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    offset = 12
    while offset + 8 <= len(data):
        tag = data[offset : offset + 4]
        length = struct.unpack_from("<I", data, offset + 4)[0]
        body = data[offset + 8 : offset + 8 + length]
        if len(body) != length:
            raise ValueError("truncated WebP file")
        yield tag, body
        offset += 8 + length + length % 2


def _chunk(tag: bytes, body: bytes) -> bytes:
    return tag + struct.pack("<I", len(body)) + body + bytes(len(body) % 2)


def _int24(value: int) -> bytes:
    return min(value, 0xFFFFFF).to_bytes(3, "little")


def _uint24(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 3], "little")
