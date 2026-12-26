"""The published asset index, a stable listing for tools that consume AASG output."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aasg import __version__
from aasg.runs import VariantKey

INDEX_FILENAME = "aasg-index.json"
INDEX_SCHEMA_VERSION = 1


def index_path(artifact_root: Path) -> Path:
    return artifact_root / INDEX_FILENAME


def read_index(artifact_root: Path) -> list[dict[str, Any]]:
    """Return the indexed assets, or raise ValueError when the index cannot be trusted."""
    try:
        data = json.loads(index_path(artifact_root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(data, dict) or data.get("schema") != INDEX_SCHEMA_VERSION:
        raise ValueError("unsupported asset index schema")
    assets = data.get("assets")
    if not isinstance(assets, list) or not all(
        isinstance(asset, dict) and _contained(artifact_root, asset.get("path")) for asset in assets
    ):
        raise ValueError("invalid asset index")
    if not all(
        asset.get("metadata") is None or _contained(artifact_root, asset["metadata"])
        for asset in assets
    ):
        raise ValueError("invalid asset index")
    if len({asset["path"] for asset in assets}) != len(assets):
        raise ValueError("duplicate paths in the asset index")
    return assets


def _contained(artifact_root: Path, value: object) -> bool:
    """Whether an indexed path stays inside the directory that holds the index."""
    if not isinstance(value, str):
        return False
    root = artifact_root.resolve()
    return (root / value).resolve().is_relative_to(root)


def update_index(
    artifact_root: Path,
    key: VariantKey,
    entries: list[dict[str, Any]],
    configured_captures: set[str],
) -> str | None:
    """Replace one variant's entries, keeping the other variants from earlier runs.

    Returns a warning when an unreadable index had to be rebuilt.
    """
    warning = None
    try:
        existing = read_index(artifact_root)
    except (OSError, ValueError) as error:
        existing = []
        warning = f"Rebuilt the unreadable asset index ({error})"
    replaced = {entry["path"] for entry in entries}
    assets = [
        asset
        for asset in existing
        if asset["path"] not in replaced
        and asset.get("capture") in configured_captures
        and tuple(asset.get(field) for field in VariantKey._fields) != key
        and (artifact_root / asset["path"]).is_file()
    ]
    for asset in assets:
        if asset.get("metadata") and not (artifact_root / asset["metadata"]).is_file():
            asset["metadata"] = None
    assets.extend(entries)
    document = {
        "schema": INDEX_SCHEMA_VERSION,
        "aasg_version": __version__,
        "updated_at": datetime.now(UTC).isoformat(),
        "assets": sorted(assets, key=lambda asset: str(asset["path"])),
    }
    destination = index_path(artifact_root)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.aasg.tmp")
    temporary.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    temporary.replace(destination)
    return warning
