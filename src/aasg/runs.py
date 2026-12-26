"""Read persisted run manifests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NamedTuple

from aasg.errors import CaptureError


class VariantKey(NamedTuple):
    capture: str
    navigation: str
    locale: str
    theme: str

    @property
    def name(self) -> str:
        return "-".join(self)

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> VariantKey:
        return cls(*(str(record[field]) for field in cls._fields))


def load_run(run_root: Path) -> dict[str, Any]:
    path = run_root / "run.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CaptureError(f"Could not read run manifest: {path}") from error
    if not isinstance(manifest, dict):
        raise CaptureError(f"Invalid run manifest: {path}")
    return manifest


def latest_capture_run(run_log_root: Path) -> tuple[Path, dict[str, Any]]:
    """Return the newest real capture run. Dry runs and renders are ignored."""
    runs: list[tuple[str, Path, dict[str, Any]]] = []
    for path in run_log_root.glob("*/run.json"):
        try:
            manifest = load_run(path.parent)
        except CaptureError:
            continue
        # Manifests older than schema 6 cannot be told apart from dry runs.
        if manifest.get("kind") == "capture" and not manifest.get("dry_run"):
            runs.append((str(manifest.get("started_at", "")), path.parent, manifest))
    if not runs:
        raise CaptureError(f"No previous capture run was found in {run_log_root}")
    _, run_root, manifest = max(runs, key=lambda run: (run[0], run[1].name))
    return run_root, manifest


def unfinished_variants(manifest: dict[str, Any]) -> list[VariantKey]:
    """Planned variants without a successful result, including ones never started."""
    succeeded = {
        VariantKey.from_record(variant)
        for variant in manifest.get("variants", [])
        if variant.get("status") == "succeeded"
    }
    return [
        key
        for key in map(VariantKey.from_record, manifest.get("planned", []))
        if key not in succeeded
    ]
