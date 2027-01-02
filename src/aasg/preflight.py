"""Host prerequisite checks shared by ``doctor``, ``capture``, and ``render``."""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from aasg.config import SOURCE_KINDS, publication_extension
from aasg.errors import AasgError, PrerequisiteError
from aasg.frames import resolve_frame
from aasg.models import AasgConfig, CaptureConfig, DeviceFrameStep
from aasg.webp import CWEBP, IMG2WEBP


def _captures(config: AasgConfig, capture_ids: Sequence[str] | None) -> list[CaptureConfig]:
    if capture_ids is None:
        return list(config.captures.values())
    return [config.captures[capture_id] for capture_id in capture_ids]


def required_render_encoders(
    config: AasgConfig, capture_ids: Sequence[str] | None = None
) -> set[str]:
    required: set[str] = set()
    for capture_config in _captures(config, capture_ids):
        for artifact in capture_config.artifacts:
            for rendition in artifact.renditions:
                pipeline = config.pipelines[rendition.pipeline]
                suffix = publication_extension(
                    rendition.extension or SOURCE_KINDS[artifact.type][1]
                ).lower()
                if artifact.type == "image":
                    if pipeline.steps or suffix == ".webp":
                        required.add("png")
                    if suffix in {".jpg", ".jpeg"}:
                        required.add("mjpeg")
                elif artifact.type == "video":
                    if pipeline.steps:
                        required.add("ffv1")
                    required.add(
                        {".webm": "libvpx-vp9", ".gif": "gif", ".webp": "png"}.get(
                            suffix, "libx264"
                        )
                    )
    return required


def ffmpeg_encoder_check(
    config: AasgConfig, ffmpeg_path: str | None, capture_ids: Sequence[str] | None = None
) -> dict[str, object]:
    required = required_render_encoders(config, capture_ids)
    if not required:
        return {
            "check": "FFmpeg encoders",
            "ok": True,
            "detail": "no encoding required by configured renditions",
        }
    if ffmpeg_path is None:
        return {"check": "FFmpeg encoders", "ok": False, "detail": "ffmpeg missing"}
    try:
        result = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"check": "FFmpeg encoders", "ok": False, "detail": str(error)}
    if result.returncode != 0:
        return {
            "check": "FFmpeg encoders",
            "ok": False,
            "detail": f"FFmpeg encoder listing failed (exit {result.returncode})",
        }
    available = set(re.findall(r"^\s*V[.A-Z]{5}\s+([A-Za-z0-9_-]+)\b", result.stdout, re.MULTILINE))
    missing = required - available
    return {
        "check": "FFmpeg encoders",
        "ok": not missing,
        "detail": f"required: {', '.join(sorted(required))}; "
        + (f"missing: {', '.join(sorted(missing))}" if missing else "all available"),
    }


def required_webp_tools(config: AasgConfig, capture_ids: Sequence[str] | None = None) -> set[str]:
    """Return the libwebp tools that the configured WebP renditions run."""
    return {
        CWEBP if artifact.type == "image" else IMG2WEBP
        for capture_config in _captures(config, capture_ids)
        for artifact in capture_config.artifacts
        for rendition in artifact.renditions
        if publication_extension(rendition.extension or SOURCE_KINDS[artifact.type][1]).lower()
        == ".webp"
    }


def webp_tool_check(
    config: AasgConfig, capture_ids: Sequence[str] | None = None
) -> dict[str, object]:
    required = sorted(required_webp_tools(config, capture_ids))
    missing = [tool for tool in required if shutil.which(tool) is None]
    if not required:
        detail = "no WebP renditions configured"
    elif missing:
        detail = f"missing: {', '.join(missing)}; install libwebp"
    else:
        detail = f"{', '.join(required)} available"
    return {"check": "WebP tools", "ok": not missing, "detail": detail}


def require_media_prerequisites(
    config: AasgConfig, config_path: Path, capture_ids: Sequence[str]
) -> None:
    """Fail before any capture work when rendering or validation could not succeed.

    Remote frames that are not cached yet are downloaded here, as rendering would do.
    """
    captures = _captures(config, capture_ids)
    artifacts = [artifact for capture in captures for artifact in capture.artifacts]
    pipelines = {rendition.pipeline for artifact in artifacts for rendition in artifact.renditions}
    problems: list[str] = []

    needs_probe = any(artifact.type in {"image", "video"} for artifact in artifacts)
    if needs_probe and shutil.which("ffprobe") is None:
        problems.append("ffprobe is missing")
    encoders = ffmpeg_encoder_check(config, shutil.which("ffmpeg"), capture_ids)
    if not encoders["ok"]:
        problems.append(f"FFmpeg encoders: {encoders['detail']}")
    webp = webp_tool_check(config, capture_ids)
    if not webp["ok"]:
        problems.append(f"WebP tools: {webp['detail']}")

    frames = {
        (step.source, step.frame)
        for pipeline_id in pipelines
        for step in config.pipelines[pipeline_id].steps
        if isinstance(step, DeviceFrameStep)
    }
    for source, frame in sorted(frames):
        try:
            resolve_frame(config, config_path, source, frame)
        except AasgError as error:
            problems.append(f"Frame {source}/{frame}: {error}")

    if problems:
        raise PrerequisiteError("Prerequisite check failed:\n  " + "\n  ".join(problems))
