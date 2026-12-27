"""Copy fresh captures from a PNV Fixtures checkout into captures/.

Usage: python docs/examples/import_captures.py <path to fixtures artifacts directory>
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

CAPTURES = Path(__file__).parent / "captures"

STILLS = "screenshots/docs/{locale}/docs-{shot}-{theme}.png"
RECORDINGS = "videos/docs/en/docs-{shot}-light.mp4"
NAVIGATION = "screenshots/raw/whatsapp-generic/en/whatsapp-generic-light-{mode}.png"

# Name here: path below the artifacts directory.
SOURCES = {
    "chat-light": STILLS.format(locale="en", shot="chat", theme="light"),
    "chat-dark": STILLS.format(locale="en", shot="chat", theme="dark"),
    "chat-es-light": STILLS.format(locale="es-ES", shot="chat", theme="light"),
    "chat-es-dark": STILLS.format(locale="es-ES", shot="chat", theme="dark"),
    "chat-ja-light": STILLS.format(locale="ja-JP", shot="chat", theme="light"),
    "chat-ja-dark": STILLS.format(locale="ja-JP", shot="chat", theme="dark"),
    "menu-light": STILLS.format(locale="en", shot="menu", theme="light"),
    "dialog-light": STILLS.format(locale="en", shot="dialog", theme="light"),
    "player": STILLS.format(locale="en", shot="player", theme="dark"),
    "navigation-gestural": NAVIGATION.format(mode="gestural"),
    "navigation-three-button": NAVIGATION.format(mode="three-button"),
    "chat-journey": RECORDINGS.format(shot="chat-journey"),
    "player-journey": RECORDINGS.format(shot="player-journey"),
}

# Captures whose sidecar a pipeline reads.
WITH_METADATA = {
    "chat-light",
    "menu-light",
    "dialog-light",
    "player",
    "chat-journey",
    "player-journey",
}


def hold_last_frame(source: Path, target: Path) -> None:
    """Copy a recording, keeping its final state on screen long enough for the last cue.

    screenrecord only writes a frame when the screen changes, so a recording ends as soon
    as the screen settles after the last gesture.
    """
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-an"]
    command += ["-vf", "fps=30,tpad=stop_mode=clone:stop_duration=1.2"]
    command += ["-c:v", "libx264", "-crf", "22", "-pix_fmt", "yuv420p", str(target)]
    subprocess.run(command, check=True)


def main(artifacts: Path) -> None:
    CAPTURES.mkdir(exist_ok=True)
    for name, relative in SOURCES.items():
        source = artifacts / relative
        target = CAPTURES / f"{name}{source.suffix}"
        if source.suffix == ".mp4":
            hold_last_frame(source, target)
        else:
            shutil.copyfile(source, target)
        if name in WITH_METADATA:
            metadata = json.loads(source.with_suffix(".metadata.json").read_text("utf-8"))
            metadata["media"] = target.name
            text = json.dumps(metadata, indent=2) + "\n"
            target.with_suffix(".metadata.json").write_text(text, "utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]))
