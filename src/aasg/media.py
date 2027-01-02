"""Typed FFmpeg media processing."""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aasg import webp
from aasg.config import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
from aasg.errors import PrerequisiteError, ProcessingError
from aasg.frames import FrameAsset, resolve_frame
from aasg.gestures import (
    execute_gesture_overlay,
    gesture_frames,
    gesture_hold_seconds,
    gesture_overlay_command,
    validate_gesture_metadata,
)
from aasg.models import (
    AasgConfig,
    BackgroundStep,
    BlurStep,
    CropStep,
    DeviceFrameStep,
    EdgeFadeStep,
    FeatherStep,
    GestureOverlayStep,
    HoldStep,
    PadStep,
    PipelineConfig,
    RedactStep,
    Region,
    ResizeStep,
    SemanticMetadata,
    TemporalFadeStep,
    TrimStep,
)

COMMAND_TIMEOUT_SECONDS = 300
WEBP_SECONDS_PER_FRAME = 0.5
# GIF delays are whole centiseconds, and browsers play anything under 2 as 10.
GIF_MAX_FRAME_RATE = 50


@dataclass
class MediaInfo:
    kind: str
    width: int
    height: int
    duration: float | None


@dataclass(frozen=True)
class ProcessingResult:
    commands: list[str]
    frames: list[dict[str, Any]]


def probe(path: Path, ffprobe: str = "ffprobe") -> MediaInfo:
    if path.suffix.lower() == ".webp":
        try:
            width, height, length = webp.read_webp(path)
        except (OSError, ValueError) as error:
            raise ProcessingError(f"Unreadable media file: {path}") from error
        return MediaInfo("video" if length else "image", width, height, length)
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_type,width,height:format=duration",
                "-of",
                "json",
                str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        data = json.loads(result.stdout)
        stream = data["streams"][0]
        duration_value = data.get("format", {}).get("duration")
        duration = float(duration_value) if duration_value is not None else None
        kind = "image" if duration is None or duration <= 0.05 else "video"
        return MediaInfo(kind, int(stream["width"]), int(stream["height"]), duration)
    except FileNotFoundError as error:
        raise PrerequisiteError(f"Executable not found: {ffprobe}") from error
    except (subprocess.SubprocessError, KeyError, ValueError, json.JSONDecodeError) as error:
        raise ProcessingError(f"Unreadable media file: {path}") from error


class MediaProcessor:
    def __init__(self, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> None:
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self._frame_bounds: dict[tuple[Path, int, int, int, int, int, int, int, int], Region] = {}

    def process(
        self,
        source: Path,
        destination: Path,
        pipeline: PipelineConfig,
        *,
        config: AasgConfig,
        config_path: Path,
        metadata_path: Path | None = None,
        variables: dict[str, str] | None = None,
        dry_run: bool = False,
    ) -> ProcessingResult:
        if not source.is_file():
            raise ProcessingError(f"Input media does not exist: {source}")
        info = probe(source, self.ffprobe)
        output_suffix = destination.suffix.lower()
        supported = IMAGE_EXTENSIONS if info.kind == "image" else VIDEO_EXTENSIONS
        if output_suffix not in supported:
            raise ProcessingError(
                f"Unsupported {info.kind} rendition extension: {output_suffix or destination.name}"
            )
        metadata = self._load_metadata(metadata_path, source.name)
        commands: list[str] = []
        frame_provenance: list[dict[str, Any]] = []
        destination.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="aasg-media-") as temporary_name:
            temporary_root = Path(temporary_name)
            current = source
            for index, step in enumerate(pipeline.steps):
                if info.kind == "video" and isinstance(step, (EdgeFadeStep, FeatherStep)):
                    raise ProcessingError(f"{step.type} supports images only")
                if info.kind == "image" and isinstance(
                    step, (TrimStep, HoldStep, TemporalFadeStep, GestureOverlayStep)
                ):
                    raise ProcessingError(f"{step.type} supports videos only")
                suffix = ".png" if info.kind == "image" else ".mkv"
                output = temporary_root / f"step-{index:02d}{suffix}"
                if isinstance(step, GestureOverlayStep):
                    gesture_metadata = validate_gesture_metadata(
                        metadata,
                        step,
                        width=info.width,
                        height=info.height,
                        duration=info.duration,
                    )
                    assert info.duration is not None
                    hold = gesture_hold_seconds(gesture_metadata, step, info.duration)
                    command = gesture_overlay_command(
                        self.ffmpeg,
                        current,
                        output,
                        width=info.width,
                        height=info.height,
                        duration=info.duration,
                        frame_rate=pipeline.frame_rate,
                        hold=hold,
                    )
                    commands.append(shlex.join(command))
                    if not dry_run:
                        execute_gesture_overlay(
                            command,
                            gesture_frames(
                                gesture_metadata,
                                step,
                                width=info.width,
                                height=info.height,
                                duration=info.duration + hold,
                                frame_rate=pipeline.frame_rate,
                            ),
                        )
                    info = MediaInfo(info.kind, info.width, info.height, info.duration + hold)
                    current = output
                    continue
                command, info, provenance = self._command_for_step(
                    current,
                    output,
                    step,
                    info,
                    metadata,
                    config,
                    config_path,
                    variables or {},
                    pipeline.frame_rate,
                )
                commands.append(shlex.join(command))
                if provenance:
                    frame_provenance.append(provenance)
                if not dry_run:
                    self._execute(command)
                current = output

            final_temporary = temporary_root / f"final{output_suffix}"
            if output_suffix == ".webp":
                commands.extend(
                    self._encode_webp(current, final_temporary, info, pipeline, dry_run=dry_run)
                )
            elif output_suffix == ".gif":
                command = self._gif_command(current, final_temporary, pipeline.frame_rate)
                commands.append(shlex.join(command))
                if not dry_run:
                    self._execute(command)
            elif info.kind == "image":
                if current.suffix.lower() == output_suffix:
                    if not pipeline.steps:
                        commands.append(
                            f"copy {shlex.quote(str(source))} {shlex.quote(str(destination))}"
                        )
                    if not dry_run:
                        shutil.copy2(current, final_temporary)
                else:
                    final_command = [
                        self.ffmpeg,
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-y",
                        "-i",
                        str(current),
                        "-frames:v",
                        "1",
                    ]
                    if output_suffix in {".jpg", ".jpeg"}:
                        final_command.extend(["-q:v", "2"])
                    final_command.append(str(final_temporary))
                    commands.append(shlex.join(final_command))
                    if not dry_run:
                        self._execute(final_command)
            else:
                padding_color = self._video_padding_color(pipeline, variables or {})
                final_command = [
                    self.ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(current),
                    "-vf",
                    f"fps={pipeline.frame_rate},"
                    "pad=ceil(iw/2)*2:ceil(ih/2)*2:0:0:"
                    f"color={padding_color},format=yuv420p",
                    "-an",
                    "-c:v",
                ]
                if output_suffix == ".webm":
                    final_command.extend(["libvpx-vp9", "-b:v", "0", "-crf", str(pipeline.crf)])
                else:
                    final_command.extend(["libx264", "-crf", str(pipeline.crf)])
                    if output_suffix in {".mp4", ".mov"}:
                        final_command.extend(["-movflags", "+faststart"])
                final_command.append(str(final_temporary))
                commands.append(shlex.join(final_command))
                if not dry_run:
                    self._execute(final_command)
            if not dry_run:
                final_temporary.replace(destination)
                probe(destination, self.ffprobe)
        return ProcessingResult(commands, frame_provenance)

    def _encode_webp(
        self,
        source: Path,
        output: Path,
        info: MediaInfo,
        pipeline: PipelineConfig,
        *,
        dry_run: bool,
    ) -> list[str]:
        if info.kind == "image":
            command = webp.still_command(source, output, quality=pipeline.quality)
            if not dry_run:
                self._execute(command)
            return [shlex.join(command)]
        frames = output.parent / "webp-frames"
        extract = [
            self.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-vf",
            f"fps={pipeline.frame_rate}",
            "-an",
            str(frames / "%06d.png"),
        ]
        # The frame list can run to thousands of names, so logs show a placeholder for it.
        summary = webp.animation_command(
            [str(frames / "*.png")],
            output,
            frame_rate=pipeline.frame_rate,
            quality=pipeline.quality,
        )
        if not dry_run:
            frames.mkdir()
            self._execute(extract)
            self._animate(frames, output, pipeline)
        return [shlex.join(extract), shlex.join(summary)]

    def _animate(self, frames: Path, output: Path, pipeline: PipelineConfig) -> None:
        # Long recordings pass the system's argument limit, so img2webp reads its arguments
        # from a file. It splits that file on whitespace, hence the relative names.
        names = [f"{frames.name}/{frame.name}" for frame in sorted(frames.glob("*.png"))]
        command = webp.animation_command(
            names, Path(output.name), frame_rate=pipeline.frame_rate, quality=pipeline.quality
        )
        arguments = output.parent / "webp-arguments.txt"
        arguments.write_text("\n".join(command[1:]), encoding="utf-8")
        self._execute(
            [command[0], arguments.name],
            # img2webp reports on stderr even when it succeeds.
            quiet=True,
            cwd=output.parent,
            timeout=COMMAND_TIMEOUT_SECONDS + len(names) * WEBP_SECONDS_PER_FRAME,
        )
        # img2webp merges identical frames, so an unchanging screen comes out as a still.
        webp.ensure_animated(output, milliseconds=round(len(names) * 1000 / pipeline.frame_rate))

    def _gif_command(self, source: Path, output: Path, frame_rate: int) -> list[str]:
        return [
            self.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-filter_complex",
            f"[0:v]fps={min(frame_rate, GIF_MAX_FRAME_RATE)},split[frames][sample];"
            "[sample]palettegen=stats_mode=diff[palette];"
            "[frames][palette]paletteuse=dither=bayer:bayer_scale=5",
            "-an",
            "-loop",
            "0",
            str(output),
        ]

    @staticmethod
    def _video_padding_color(pipeline: PipelineConfig, variables: dict[str, str]) -> str:
        for step in reversed(pipeline.steps):
            if isinstance(step, DeviceFrameStep) and step.background is not None:
                return MediaProcessor._variant_value(
                    step.background, variables, "device-frame background"
                )
            if isinstance(step, BackgroundStep):
                return MediaProcessor._variant_value(step.color, variables, "background color")
        return "black"

    @staticmethod
    def _load_metadata(path: Path | None, media_name: str) -> SemanticMetadata | None:
        if path is None:
            return None
        try:
            metadata = SemanticMetadata.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ProcessingError(f"Invalid semantic metadata: {path}") from error
        if metadata.media != media_name:
            raise ProcessingError(
                f"Semantic metadata names {metadata.media!r}, expected {media_name!r}"
            )
        return metadata

    def _command_for_step(
        self,
        source: Path,
        output: Path,
        step: object,
        info: MediaInfo,
        metadata: SemanticMetadata | None,
        config: AasgConfig,
        config_path: Path,
        variables: dict[str, str],
        frame_rate: int,
    ) -> tuple[list[str], MediaInfo, dict[str, Any] | None]:
        if isinstance(step, ResizeStep):
            width = step.width
            height = step.height
            if width is None:
                assert height is not None
                width = max(1, round(info.width * height / info.height))
            if height is None:
                height = max(1, round(info.height * width / info.width))
            if step.width is None or step.height is None or step.fit == "stretch":
                expression = f"scale={width}:{height}"
            elif step.fit == "contain":
                expression = (
                    f"scale={step.width}:{step.height}:force_original_aspect_ratio=decrease,"
                    # Without an alpha channel the transparent padding would render as black.
                    "format=rgba,"
                    f"pad={step.width}:{step.height}:(ow-iw)/2:(oh-ih)/2:color=black@0"
                )
            else:
                expression = (
                    f"scale={step.width}:{step.height}:force_original_aspect_ratio=increase,"
                    f"crop={step.width}:{step.height}"
                )
            return (
                self._filtered(source, output, expression, info),
                MediaInfo(info.kind, width, height, info.duration),
                None,
            )
        if isinstance(step, CropStep):
            region = self._crop_region(step, metadata, info)
            expression = f"crop={region.width}:{region.height}:{region.x}:{region.y}"
            return (
                self._filtered(source, output, expression, info),
                MediaInfo(info.kind, region.width, region.height, info.duration),
                None,
            )
        if isinstance(step, PadStep):
            if step.width < info.width or step.height < info.height:
                raise ProcessingError("pad dimensions cannot be smaller than the input")
            expression = (
                f"format=rgba,pad={step.width}:{step.height}:(ow-iw)/2:(oh-ih)/2:color={step.color}"
            )
            return (
                self._filtered(source, output, expression, info),
                MediaInfo(info.kind, step.width, step.height, info.duration),
                None,
            )
        if isinstance(step, BackgroundStep):
            color = self._variant_value(step.color, variables, "background color")
            command = self._background(source, output, color, info)
            return command, info, None
        if isinstance(step, BlurStep):
            return self._filtered(source, output, f"gblur=sigma={step.sigma}", info), info, None
        if isinstance(step, RedactStep):
            command = self._redact(source, output, step, info, metadata)
            return command, info, None
        if isinstance(step, EdgeFadeStep):
            expression = self._alpha_expression(step.edges, step.pixels)
            command = self._alpha_mask(source, output, expression, info)
            return command, info, None
        if isinstance(step, FeatherStep):
            if step.corners == "rounded":
                expression = self._rounded_alpha_expression(step.pixels, info)
            else:
                expression = self._alpha_expression(["top", "right", "bottom", "left"], step.pixels)
            command = self._alpha_mask(source, output, self._eased(expression), info)
            return command, info, None
        if isinstance(step, TrimStep):
            expression = (
                f"trim=start={step.start_seconds}:duration={step.duration_seconds},"
                "setpts=PTS-STARTPTS"
            )
            command = self._filtered(source, output, expression, info)
            return (
                command,
                MediaInfo(info.kind, info.width, info.height, step.duration_seconds),
                None,
            )
        if isinstance(step, HoldStep):
            if info.duration is None:
                raise ProcessingError("hold requires a video with a known duration")
            held = MediaInfo(info.kind, info.width, info.height, info.duration + step.seconds)
            expression = f"fps={frame_rate},tpad=stop_mode=clone:stop_duration={step.seconds}"
            return self._filtered(source, output, expression, held), held, None
        if isinstance(step, TemporalFadeStep):
            filters: list[str] = []
            if step.in_seconds:
                filters.append(f"fade=t=in:st=0:d={step.in_seconds}")
            if step.out_seconds:
                if info.duration is None or step.out_seconds > info.duration:
                    raise ProcessingError("temporal fade-out requires a known, sufficient duration")
                filters.append(
                    f"fade=t=out:st={info.duration - step.out_seconds}:d={step.out_seconds}"
                )
            return self._filtered(source, output, ",".join(filters) or "null", info), info, None
        if isinstance(step, DeviceFrameStep):
            asset = resolve_frame(config, config_path, step.source, step.frame)
            background = (
                self._variant_value(step.background, variables, "device-frame background")
                if step.background is not None
                else None
            )
            crop = self._frame_crop(asset) if step.crop_to_frame else None
            command = self._device_frame(source, output, step, info, asset, background, crop)
            size = asset.metadata.frame_size
            provenance = dict(asset.provenance)
            if crop is not None:
                provenance["crop"] = {
                    "mode": "alpha_bounds",
                    "x": crop.x,
                    "y": crop.y,
                    "width": crop.width,
                    "height": crop.height,
                }
            return (
                command,
                MediaInfo(
                    info.kind,
                    crop.width if crop is not None else size["width"],
                    crop.height if crop is not None else size["height"],
                    info.duration,
                ),
                provenance,
            )
        raise ProcessingError(f"Unsupported pipeline step: {step!r}")

    def _filtered(self, source: Path, output: Path, expression: str, info: MediaInfo) -> list[str]:
        command = [
            self.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-vf",
            expression,
        ]
        return self._output_options(command, output, info)

    def _background(self, source: Path, output: Path, color: str, info: MediaInfo) -> list[str]:
        command = [
            self.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s={info.width}x{info.height},format=bgra",
            "-i",
            str(source),
            "-filter_complex",
            "[0:v][1:v]overlay=0:0:format=auto:shortest=1",
        ]
        return self._output_options(command, output, info)

    def _redact(
        self,
        source: Path,
        output: Path,
        step: RedactStep,
        info: MediaInfo,
        metadata: SemanticMetadata | None,
    ) -> list[str]:
        if metadata is None:
            raise ProcessingError("redact requires semantic metadata")
        regions = [self._metadata_region(metadata, name) for name in step.regions]
        if step.mode == "solid":
            expression = ",".join(
                f"drawbox=x={r.x}:y={r.y}:w={r.width}:h={r.height}:color={step.color}:t=fill"
                for r in regions
            )
            return self._filtered(source, output, expression, info)
        chains: list[str] = []
        current = "0:v"
        for index, region in enumerate(regions):
            chains.append(f"[{current}]split[base{index}][blur{index}]")
            chains.append(
                f"[blur{index}]crop={region.width}:{region.height}:{region.x}:{region.y},"
                f"gblur=sigma={step.sigma}[patch{index}]"
            )
            next_label = f"redacted{index}"
            chains.append(f"[base{index}][patch{index}]overlay={region.x}:{region.y}[{next_label}]")
            current = next_label
        command = [
            self.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-filter_complex",
            ";".join(chains),
            "-map",
            f"[{current}]",
        ]
        return self._output_options(command, output, info)

    def _alpha_mask(
        self, source: Path, output: Path, expression: str, info: MediaInfo
    ) -> list[str]:
        command = [
            self.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-f",
            "lavfi",
            "-i",
            f"color=white:s={info.width}x{info.height}",
            "-filter_complex",
            # Multiply by the alpha already there, so transparent areas stay transparent.
            "[0:v]format=rgba,split[base][source];[source]alphaextract[kept];"
            f"[1:v]format=gray,geq=lum='{expression}'[mask];"
            "[kept][mask]blend=all_mode=multiply[alpha];[base][alpha]alphamerge",
        ]
        return self._output_options(command, output, info)

    def _device_frame(
        self,
        source: Path,
        output: Path,
        step: DeviceFrameStep,
        info: MediaInfo,
        asset: FrameAsset,
        background: str | None,
        crop: Region | None,
    ) -> list[str]:
        screen = asset.metadata.screen
        frame_size = asset.metadata.frame_size
        if step.fit == "stretch":
            fit = f"scale={screen.width}:{screen.height}"
        elif step.fit == "contain":
            fit = (
                f"scale={screen.width}:{screen.height}:force_original_aspect_ratio=decrease,"
                f"pad={screen.width}:{screen.height}:(ow-iw)/2:(oh-ih)/2:color=black"
            )
        else:
            fit = (
                f"scale={screen.width}:{screen.height}:force_original_aspect_ratio=increase,"
                f"crop={screen.width}:{screen.height}"
            )
        filter_parts = [
            f"[0:v]{fit},format=rgba[screen]",
            f"color=c=black@0.0:s={frame_size['width']}x{frame_size['height']},format=rgba[canvas]",
            f"[canvas][screen]overlay={screen.x}:{screen.y}:format=auto:shortest=1[screen_canvas]",
            "[2:v]format=gray[mask]",
            "[screen_canvas][mask]alphamerge[masked]",
            "[masked][1:v]overlay=0:0:format=auto:shortest=1[framed]",
        ]
        final_label = "framed"
        if background:
            filter_parts.extend(
                [
                    f"color=c={background}:s={frame_size['width']}x{frame_size['height']}[bg]",
                    "[bg][framed]overlay=0:0:format=auto:shortest=1[final]",
                ]
            )
            final_label = "final"
        if crop is not None and (
            crop.x != 0
            or crop.y != 0
            or crop.width != frame_size["width"]
            or crop.height != frame_size["height"]
        ):
            filter_parts.append(
                f"[{final_label}]crop={crop.width}:{crop.height}:{crop.x}:{crop.y}[cropped]"
            )
            final_label = "cropped"
        command = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source)]
        if info.kind == "video":
            command.extend(["-loop", "1"])
        command.extend(["-i", str(asset.frame_path)])
        if info.kind == "video":
            command.extend(["-loop", "1"])
        command.extend(
            [
                "-i",
                str(asset.mask_path),
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                f"[{final_label}]",
            ]
        )
        return self._output_options(command, output, info)

    def _frame_crop(self, asset: FrameAsset) -> Region:
        frame_size = asset.metadata.frame_size
        screen = asset.metadata.screen
        frame_path = asset.frame_path.resolve()
        stat = frame_path.stat()
        width = frame_size["width"]
        height = frame_size["height"]
        key = (
            frame_path,
            stat.st_size,
            stat.st_mtime_ns,
            width,
            height,
            screen.x,
            screen.y,
            screen.width,
            screen.height,
        )
        cached = self._frame_bounds.get(key)
        if cached is not None:
            return cached
        dimensions = probe(frame_path, self.ffprobe)
        if (dimensions.width, dimensions.height) != (width, height):
            raise ProcessingError(f"Frame dimensions do not match frameSize metadata: {frame_path}")
        command = [
            self.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(frame_path),
            "-vf",
            "format=rgba,alphaextract",
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "pipe:1",
        ]
        try:
            result = subprocess.run(command, check=True, capture_output=True, timeout=30)
        except FileNotFoundError as error:
            raise PrerequisiteError(f"Executable not found: {self.ffmpeg}") from error
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise ProcessingError(f"Could not inspect frame alpha: {frame_path}") from error
        alpha = result.stdout
        expected_size = width * height
        if len(alpha) != expected_size:
            raise ProcessingError(f"Frame dimensions do not match frameSize metadata: {frame_path}")
        min_x = width
        min_y = height
        max_x = -1
        max_y = -1
        for index, value in enumerate(alpha):
            if value == 0:
                continue
            x = index % width
            y = index // width
            min_x = min(min_x, x)
            min_y = min(min_y, y)
            max_x = max(max_x, x)
            max_y = max(max_y, y)
        if max_x < 0 or max_y < 0:
            raise ProcessingError(f"Cannot crop a fully transparent device frame: {frame_path}")
        crop = Region(
            x=min_x,
            y=min_y,
            width=max_x - min_x + 1,
            height=max_y - min_y + 1,
        )
        if (
            screen.x < crop.x
            or screen.y < crop.y
            or screen.x + screen.width > crop.x + crop.width
            or screen.y + screen.height > crop.y + crop.height
        ):
            raise ProcessingError(
                f"Frame alpha bounds do not contain the configured screen rectangle: {frame_path}"
            )
        self._frame_bounds[key] = crop
        return crop

    @staticmethod
    def _variant_value(
        value: str | dict[str, str], variables: dict[str, str], description: str
    ) -> str:
        if isinstance(value, str):
            return value
        theme = variables.get("theme")
        if theme is None or theme not in value:
            raise ProcessingError(f"{description} requires a configured --theme value")
        return value[theme]

    @staticmethod
    def _crop_region(step: CropStep, metadata: SemanticMetadata | None, info: MediaInfo) -> Region:
        if step.region:
            if metadata is None:
                raise ProcessingError(f"crop region {step.region!r} requires semantic metadata")
            original = MediaProcessor._metadata_region(metadata, step.region)
        else:
            assert step.x is not None and step.y is not None
            assert step.width is not None and step.height is not None
            original = Region(x=step.x, y=step.y, width=step.width, height=step.height)
        right = original.x + original.width
        bottom = original.y + original.height
        if right > info.width or bottom > info.height:
            raise ProcessingError("crop exceeds media bounds")
        x = max(0, original.x - step.padding)
        y = max(0, original.y - step.padding)
        return Region(
            x=x,
            y=y,
            width=min(info.width, right + step.padding) - x,
            height=min(info.height, bottom + step.padding) - y,
        )

    @staticmethod
    def _metadata_region(metadata: SemanticMetadata, name: str) -> Region:
        try:
            return metadata.regions[name]
        except KeyError as error:
            raise ProcessingError(f"Semantic region not found: {name}") from error

    @staticmethod
    def _alpha_expression(edges: Sequence[str], pixels: int) -> str:
        terms = ["1"]
        mapping = {
            "top": f"Y/{pixels}",
            "right": f"(W-1-X)/{pixels}",
            "bottom": f"(H-1-Y)/{pixels}",
            "left": f"X/{pixels}",
        }
        terms.extend(mapping[edge] for edge in edges)
        expression = terms[0]
        for term in terms[1:]:
            expression = f"min({expression},{term})"
        return f"255*max(0,{expression})"

    @staticmethod
    def _eased(expression: str) -> str:
        # A straight ramp leaves dark content readable close to the edge. Cubing a
        # smoothstep keeps the outer part of the band all but transparent and still
        # meets the opaque middle without a crease.
        ramp = f"(({expression})/255)"
        return f"255*pow({ramp}*{ramp}*(3-2*{ramp}),3)"

    @staticmethod
    def _rounded_alpha_expression(pixels: int, info: MediaInfo) -> str:
        # Distance into the fade band along each axis. Combining them radially rounds the
        # corners, where taking the smaller alpha of the two would leave a mitred seam.
        # A band wider than half the media would leave even the center transparent.
        across = max(1, min(pixels, (info.width - 1) // 2))
        down = max(1, min(pixels, (info.height - 1) // 2))
        horizontal = f"max(0,{across}-min(X,W-1-X))/{across}"
        vertical = f"max(0,{down}-min(Y,H-1-Y))/{down}"
        return f"255*max(0,1-hypot({horizontal},{vertical}))"

    @staticmethod
    def _output_options(command: list[str], output: Path, info: MediaInfo) -> list[str]:
        if info.kind == "image":
            return [*command, "-frames:v", "1", str(output)]
        duration = ["-t", f"{info.duration:.6f}"] if info.duration is not None else []
        return [
            *command,
            *duration,
            "-an",
            "-c:v",
            "ffv1",
            "-pix_fmt",
            "bgra",
            str(output),
        ]

    @staticmethod
    def _execute(
        command: list[str],
        *,
        quiet: bool = False,
        cwd: Path | None = None,
        timeout: float = COMMAND_TIMEOUT_SECONDS,
    ) -> None:
        try:
            subprocess.run(command, check=True, timeout=timeout, capture_output=quiet, cwd=cwd)
        except FileNotFoundError as error:
            raise PrerequisiteError(f"Executable not found: {command[0]}") from error
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            # Captured output never reached the terminal, so the error has to carry it.
            captured = (error.stderr or b"").decode("utf-8", errors="replace").strip()
            detail = f": {captured[-2000:]}" if captured else ""
            raise ProcessingError(f"Media command failed: {shlex.join(command)}{detail}") from error
        except OSError as error:
            raise ProcessingError(f"Could not run {command[0]}: {error}") from error
