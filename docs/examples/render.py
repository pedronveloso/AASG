"""Render the documentation examples from the committed captures.

Run from the repository root with `uv run python docs/examples/render.py`.
AASG renders every file, including the WebP stills, so this needs FFmpeg and libwebp.
No device is involved.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from aasg.config import load_config
from aasg.media import MediaProcessor, probe
from aasg.models import PipelineConfig, ResizeStep

ROOT = Path(__file__).parent
CAPTURES = ROOT / "captures"
OUTPUT = ROOT.parent / "public" / "media" / "examples"
STILL_WIDTH = 540

# Output name: (pipeline, capture, theme for theme-keyed colors).
STILLS: dict[str, tuple[str | None, str, str]] = {
    "resize-contain": ("resize-contain", "chat-light", "light"),
    "resize-cover": ("resize-cover", "chat-light", "light"),
    "resize-stretch": ("resize-stretch", "chat-light", "light"),
    "half-width": ("half-width", "chat-light", "light"),
    "crop-literal": ("crop-literal", "chat-light", "light"),
    "menu": (None, "menu-light", "light"),
    "menu-crop": ("menu-crop", "menu-light", "light"),
    "menu-edge": ("menu-edge", "menu-light", "light"),
    "menu-highlight": ("menu-highlight", "menu-light", "light"),
    "dialog": (None, "dialog-light", "light"),
    "dialog-crop": ("dialog-crop", "dialog-light", "light"),
    "dialog-highlight": ("dialog-highlight", "dialog-light", "light"),
    "dialog-highlight-square": ("dialog-highlight-square", "dialog-light", "light"),
    "pad-color": ("pad-color", "chat-light", "light"),
    "pad-background-light": ("pad-background", "chat-light", "light"),
    "pad-background-dark": ("pad-background", "chat-dark", "dark"),
    "blur": ("blur", "chat-light", "light"),
    "redact-before": (None, "chat-light", "light"),
    "redact-blur": ("redact-blur", "chat-light", "light"),
    "redact-solid": ("redact-solid", "chat-light", "light"),
    "edge-fade": ("edge-fade", "player", "light"),
    "player": (None, "player", "light"),
    "frame": ("frame", "chat-light", "light"),
    "frame-background": ("frame-background", "chat-light", "light"),
    "frame-cropped": ("frame-cropped", "chat-light", "light"),
    "frame-contain": ("frame-contain", "player", "light"),
    "frame-cover": ("frame-cover", "player", "light"),
    "frame-stretch": ("frame-stretch", "player", "light"),
    "chat-light": (None, "chat-light", "light"),
    "chat-dark": (None, "chat-dark", "dark"),
    "chat-es-light": (None, "chat-es-light", "light"),
    "chat-es-dark": (None, "chat-es-dark", "dark"),
    "chat-ja-light": (None, "chat-ja-light", "light"),
    "chat-ja-dark": (None, "chat-ja-dark", "dark"),
    "navigation-gestural": (None, "navigation-gestural", "light"),
    "navigation-three-button": (None, "navigation-three-button", "light"),
}

# Output file: (pipeline, recording). The extension picks the format.
VIDEOS: dict[str, tuple[str, str]] = {
    "gestures.mp4": ("gestures", "chat-journey"),
    "gestures-reduced.mp4": ("gestures-reduced", "chat-journey"),
    "gestures-drag.mp4": ("gestures-colors", "player-journey"),
    "trim-fade.mp4": ("trim-fade", "chat-journey"),
    "linger.mp4": ("linger", "chat-journey"),
    "small-loop.webp": ("small-loop", "chat-journey"),
    "small-loop.gif": ("small-loop", "chat-journey"),
}


def main() -> None:
    config_path = ROOT / "aasg.yaml"
    config = load_config(config_path)
    processor = MediaProcessor()
    OUTPUT.mkdir(parents=True, exist_ok=True)

    def process(pipeline: PipelineConfig, source: Path, output: Path, theme: str) -> None:
        metadata = source.with_suffix(".metadata.json")
        processor.process(
            source,
            output,
            pipeline,
            config=config,
            config_path=config_path,
            metadata_path=metadata if metadata.is_file() else None,
            variables={"theme": theme},
        )

    with tempfile.TemporaryDirectory() as temporary:
        for name, (pipeline_id, capture, theme) in STILLS.items():
            rendered = CAPTURES / f"{capture}.png"
            if pipeline_id is not None:
                output = Path(temporary) / f"{name}.png"
                process(config.pipelines[pipeline_id], rendered, output, theme)
                rendered = output
            # The page shows stills small, so wide ones are scaled down on the way to WebP.
            steps = (
                [ResizeStep(type="resize", width=STILL_WIDTH)]
                if probe(rendered).width > STILL_WIDTH
                else []
            )
            process(PipelineConfig(steps=[*steps]), rendered, OUTPUT / f"{name}.webp", theme)
        for file_name, (pipeline_id, capture) in VIDEOS.items():
            source = CAPTURES / f"{capture}.mp4"
            process(config.pipelines[pipeline_id], source, OUTPUT / file_name, "light")


if __name__ == "__main__":
    main()
