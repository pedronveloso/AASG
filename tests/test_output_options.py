"""Feather corners, holding, proportional resizing, edge-clamped crops, WebP, and GIF."""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import write_config
from pydantic import ValidationError

from aasg.config import load_config
from aasg.errors import ProcessingError
from aasg.media import MediaProcessor, ProcessingResult, probe
from aasg.models import FeatherStep, PipelineConfig
from aasg.preflight import required_render_encoders, required_webp_tools, webp_tool_check
from aasg.webp import still_command

needs_libwebp = pytest.mark.skipif(
    shutil.which("cwebp") is None or shutil.which("img2webp") is None,
    reason="libwebp tools are not installed",
)


def ffmpeg(*arguments: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *arguments], check=True)


def make_image(path: Path, size: str = "100x60") -> None:
    ffmpeg("-f", "lavfi", "-i", f"color=red:s={size}", "-frames:v", "1", str(path))


def make_video(path: Path, seconds: float = 1.0) -> None:
    source = f"testsrc=size=120x80:rate=10:duration={seconds}"
    ffmpeg("-f", "lavfi", "-i", source, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path))


def alpha(path: Path, x: int, y: int) -> int:
    select = f"format=rgba,crop=1:1:{x}:{y}"
    raw = ["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"]
    pixel = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", select, *raw],
        check=True,
        capture_output=True,
    ).stdout
    return pixel[3]


def process(
    root: Path, source: Path, output: Path, *steps: dict[str, object], dry_run: bool = False
) -> ProcessingResult:
    path = write_config(root, {"pipelines": {"test": {"frame_rate": 10, "steps": list(steps)}}})
    config = load_config(path)
    metadata = source.with_suffix(".metadata.json")
    return MediaProcessor().process(
        source,
        output,
        config.pipelines["test"],
        config=config,
        config_path=path,
        metadata_path=metadata if metadata.is_file() else None,
        dry_run=dry_run,
    )


def test_feather_rounds_corners_unless_square_is_requested(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    make_image(source, "100x100")
    rounded = tmp_path / "rounded.png"
    square = tmp_path / "square.png"

    process(tmp_path, source, rounded, {"type": "feather", "pixels": 40})
    process(tmp_path, source, square, {"type": "feather", "pixels": 40, "corners": "square"})

    # Straight edges fade alike; near a corner the rounded fade is further out.
    assert alpha(rounded, 20, 50) == alpha(square, 20, 50)
    assert alpha(rounded, 20, 20) < alpha(square, 20, 20)
    assert alpha(rounded, 0, 0) == 0
    assert alpha(rounded, 50, 50) == 255


def test_feather_radius_rounds_the_opaque_area(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    make_image(source, "200x200")
    sharp = tmp_path / "sharp.png"
    rounded = tmp_path / "rounded.png"

    process(tmp_path, source, sharp, {"type": "feather", "pixels": 20, "radius": 0})
    process(tmp_path, source, rounded, {"type": "feather", "pixels": 20, "radius": 40})

    # The corner of the opaque area is cut by the radius; the straight edges are not.
    assert alpha(sharp, 20, 20) == 255
    assert alpha(rounded, 20, 20) < 128
    assert alpha(sharp, 20, 100) == alpha(rounded, 20, 100) == 255
    assert alpha(rounded, 40, 40) == 255


def test_feather_radius_requires_rounded_corners() -> None:
    with pytest.raises(ValidationError, match="rounded corners"):
        FeatherStep(type="feather", pixels=10, corners="square", radius=4)


@pytest.mark.parametrize(
    ("step", "expected"),
    [({"width": 50}, (50, 30)), ({"height": 120}, (200, 120))],
)
def test_resize_with_one_dimension_keeps_the_aspect_ratio(
    tmp_path: Path, step: dict[str, int], expected: tuple[int, int]
) -> None:
    source = tmp_path / "source.png"
    make_image(source)
    output = tmp_path / "resized.png"

    process(tmp_path, source, output, {"type": "resize", **step})

    assert (probe(output).width, probe(output).height) == expected


@pytest.mark.parametrize("step", [{}, {"width": 10, "fit": "cover"}])
def test_resize_rejects_ambiguous_dimensions(step: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="resize"):
        PipelineConfig.model_validate({"steps": [{"type": "resize", **step}]})


def test_crop_padding_stops_at_the_media_edges(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    make_image(source)
    output = tmp_path / "cropped.png"
    crop = {"type": "crop", "x": 5, "y": 10, "width": 40, "height": 20, "padding": 30}

    process(tmp_path, source, output, crop)

    assert (probe(output).width, probe(output).height) == (75, 60)
    with pytest.raises(ProcessingError, match="exceeds media bounds"):
        process(tmp_path, source, output, {**crop, "x": 90})


def test_hold_keeps_the_last_frame_on_screen(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    make_video(source)
    output = tmp_path / "held.mp4"

    process(tmp_path, source, output, {"type": "hold", "seconds": 1.5})

    assert probe(output).duration == pytest.approx(2.5, abs=0.15)


def test_gesture_overlay_holds_the_last_frame_for_a_late_cue(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    make_video(source)
    source.with_suffix(".metadata.json").write_text(
        json.dumps(
            {
                "schema": 2,
                "media": source.name,
                "coordinate_space": {"width": 120, "height": 80, "origin": "top-left"},
                "gestures": [{"type": "tap", "at_ms": 900, "x": 60, "y": 40}],
            }
        )
    )
    output = tmp_path / "tapped.mp4"

    # The tap cue needs 480 ms from 900 ms, which ends 380 ms after the recording.
    process(tmp_path, source, output, {"type": "gesture_overlay", "radius_px": 10})

    assert probe(output).duration == pytest.approx(1.4, abs=0.1)


def test_hold_has_a_dry_run(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    make_video(source)
    output = tmp_path / "planned.mp4"

    result = process(tmp_path, source, output, {"type": "hold", "seconds": 1.5}, dry_run=True)

    planned = shlex.split(result.commands[0])
    assert "fps=10,tpad=stop_mode=clone:stop_duration=1.5" in planned
    assert float(planned[planned.index("-t") + 1]) == pytest.approx(2.5, abs=0.1)
    assert not output.exists()


@needs_libwebp
def test_webp_still_keeps_transparency(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    make_image(source)
    output = tmp_path / "still.webp"
    pad = {"type": "pad", "width": 140, "height": 100}

    result = process(tmp_path, source, output, pad)

    info = probe(output)
    assert (info.kind, info.width, info.height) == ("image", 140, 100)
    assert any(command.startswith("cwebp") for command in result.commands)
    decoded = tmp_path / "decoded.png"
    ffmpeg("-i", str(output), str(decoded))
    assert alpha(decoded, 0, 0) == 0
    assert alpha(decoded, 70, 50) == 255


@needs_libwebp
def test_animated_webp_plays_for_the_length_of_the_video(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    make_video(source)
    output = tmp_path / "loop.webp"

    process(tmp_path, source, output, {"type": "resize", "width": 60})

    info = probe(output)
    assert (info.kind, info.width, info.height) == ("video", 60, 40)
    assert info.duration == pytest.approx(1.0, abs=0.1)


def test_gif_rendition_is_a_looping_video(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    make_video(source)
    output = tmp_path / "loop.gif"

    process(tmp_path, source, output, {"type": "resize", "width": 60})

    info = probe(output)
    assert (info.width, info.height) == (60, 40)
    assert info.duration == pytest.approx(1.0, abs=0.15)
    assert output.read_bytes()[:6] == b"GIF89a"


@pytest.mark.parametrize("suffix", ["webp", "gif"])
def test_new_video_formats_have_a_dry_run(tmp_path: Path, suffix: str) -> None:
    source = tmp_path / "source.mp4"
    make_video(source)
    output = tmp_path / f"planned.{suffix}"

    result = process(tmp_path, source, output, dry_run=True)

    encode = shlex.split(result.commands[-1])
    assert encode[encode.index("-loop") + 1] == "0"
    if suffix == "webp":
        assert encode[encode.index("-q") + 1] == "85"
    assert not output.exists()


def test_pipeline_quality_reaches_cwebp(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    make_image(source)

    command = still_command(source, tmp_path / "out.webp", quality=40)

    assert command[command.index("-q") + 1] == "40"


@needs_libwebp
def test_lossless_webp_dimensions_are_read(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    make_image(source)
    output = tmp_path / "lossless.webp"
    subprocess.run(["cwebp", "-quiet", "-lossless", str(source), "-o", str(output)], check=True)

    assert (probe(output).width, probe(output).height) == (100, 60)


def test_webp_tools_are_required_only_for_webp_renditions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rendition = {"publish_dir": "store/{locale}", "pipeline": "test", "extension": ".webp"}
    artifact = {"id": "home", "type": "image", "publish_dir": "raw/{locale}"}
    capture = {"label": "Home", "test": "example.HomeCaptureTest"}
    path = write_config(
        tmp_path,
        {
            "pipelines": {"test": {"steps": []}},
            "captures": {
                "home": {**capture, "artifacts": [{**artifact, "renditions": [rendition]}]}
            },
        },
    )
    config = load_config(path)
    monkeypatch.setattr("aasg.preflight.shutil.which", lambda name: None)

    assert required_webp_tools(config) == {"cwebp"}
    # cwebp reads the captured PNG itself, so FFmpeg encodes nothing.
    assert required_render_encoders(config) == set()
    assert webp_tool_check(config) == {
        "check": "WebP tools",
        "ok": False,
        "detail": "missing: cwebp; install libwebp",
    }


def test_quiet_commands_report_their_error_output() -> None:
    command = [sys.executable, "-c", "import sys; sys.exit('no frames to encode')"]

    with pytest.raises(ProcessingError, match="no frames to encode"):
        MediaProcessor._execute(command, quiet=True)


@pytest.mark.parametrize("corners", ["rounded", "square"])
def test_feather_keeps_transparent_areas_transparent(tmp_path: Path, corners: str) -> None:
    source = tmp_path / "source.png"
    make_image(source)
    output = tmp_path / "feathered.png"

    process(
        tmp_path,
        source,
        output,
        {"type": "pad", "width": 300, "height": 200},
        {"type": "feather", "pixels": 10, "corners": corners},
    )

    assert alpha(output, 40, 100) == 0
    assert alpha(output, 150, 100) == 255


def test_rounded_feather_wider_than_the_image_stays_visible(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    make_image(source, "300x120")
    output = tmp_path / "feathered.png"

    process(tmp_path, source, output, {"type": "feather", "pixels": 400})

    assert alpha(output, 150, 60) > 240


def test_gif_frame_rate_is_capped(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    make_video(source)
    path = write_config(tmp_path)
    config = load_config(path)

    result = MediaProcessor().process(
        source,
        tmp_path / "fast.gif",
        PipelineConfig(steps=[], frame_rate=120),
        config=config,
        config_path=path,
        dry_run=True,
    )

    assert "fps=50," in result.commands[-1]


@needs_libwebp
@pytest.mark.skipif(shutil.which("webpmux") is None, reason="webpmux is not installed")
def test_unchanging_video_is_still_an_animation(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=120x80:r=10:d=2", "-pix_fmt", "yuv420p", str(source))
    output = tmp_path / "still.webp"

    process(tmp_path, source, output, {"type": "hold", "seconds": 1})

    info = probe(output)
    assert (info.kind, info.width, info.height) == ("video", 120, 80)
    assert info.duration == pytest.approx(3.0, abs=0.15)
    # webpmux rejects a malformed animation, and older FFmpeg cannot decode one at all.
    frame = tmp_path / "frame.webp"
    subprocess.run(["webpmux", "-get", "frame", "1", str(output), "-o", str(frame)], check=True)
    assert (probe(frame).width, probe(frame).height) == (120, 80)


@needs_libwebp
def test_long_animation_passes_its_frames_in_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.mp4"
    make_video(source)
    commands: list[list[str]] = []
    run = MediaProcessor._execute

    def record(command: list[str], **options: Any) -> None:
        commands.append(command)
        run(command, **options)

    monkeypatch.setattr(MediaProcessor, "_execute", staticmethod(record))

    process(tmp_path, source, tmp_path / "loop.webp")

    assert commands[-1] == ["img2webp", "webp-arguments.txt"]
