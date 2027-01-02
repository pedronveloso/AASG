"""WebP output through libwebp's command line tools.

FFmpeg builds often lack a WebP encoder (Homebrew's is one), and older ones cannot read
animated WebP, so AASG writes WebP with ``cwebp`` and ``img2webp`` and reads it itself.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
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


def read_webp(path: Path) -> tuple[int, int, float | None]:
    """Return the width, height, and animation length in seconds of a WebP file.

    Raises ``ValueError`` when the file is not a readable WebP.
    """
    data = path.read_bytes()
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("not a WebP file")
    size: tuple[int, int] | None = None
    milliseconds = 0
    offset = 12
    while offset + 8 <= len(data):
        tag = data[offset : offset + 4]
        length = struct.unpack_from("<I", data, offset + 4)[0]
        body = data[offset + 8 : offset + 8 + length]
        if len(body) != length:
            raise ValueError("truncated WebP file")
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
        offset += 8 + length + length % 2
    if size is None:
        raise ValueError("WebP file has no image")
    duration = milliseconds / 1000 if milliseconds else None
    return size[0], size[1], duration


def _uint24(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 3], "little")
