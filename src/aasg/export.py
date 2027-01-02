"""Copy indexed assets into another tool's project."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aasg.artifacts import publish_atomically, sha256
from aasg.config import project_path, resolve_inside
from aasg.errors import ConfigurationError, ProcessingError
from aasg.index import index_path, read_index
from aasg.models import (
    AasgConfig,
    DragGesture,
    GestureCoordinateSpace,
    GesturePoint,
    SemanticMetadata,
    SwipeGesture,
    TapGesture,
    TimedGesturePoint,
)

ASSET_DIR = "assets/aasg"
DATA_DIR = "aasg"
ROW_FIELDS = ("name", "locale", "theme", "navigation")


@dataclass(frozen=True)
class ExportResult:
    files: list[str]
    """Paths written, or planned, relative to the destination."""
    rows: list[dict[str, str]]
    warnings: list[str]


def export_hyperframes(
    config: AasgConfig,
    config_path: Path,
    destination: Path,
    *,
    captures: list[str],
    locales: list[str],
    themes: list[str],
    dry_run: bool = False,
) -> ExportResult:
    """Write assets, batch rows, variable declarations, and media facts for HyperFrames."""
    artifact_root = project_path(config_path, config.project.artifact_root)
    selected = _selected_assets(artifact_root, captures, locales, themes)
    # A <video> element cannot play an animated image, which is what these two are.
    assets = [asset for asset in selected if not _animated_image(asset)]
    variables = _variable_names(config, assets)
    copies: list[tuple[Path, Path]] = []
    media: list[dict[str, Any]] = []
    for asset, variable in zip(assets, variables, strict=True):
        source = resolve_inside(artifact_root, asset["path"])
        if not source.is_file() or sha256(source) != asset["sha256"]:
            raise ProcessingError(
                f"Published asset changed since it was indexed: {asset['path']}. "
                "Capture or render it again."
            )
        relative = f"{ASSET_DIR}/{asset['path']}"
        copies.append((source, resolve_inside(destination, relative)))
        record = {
            key: asset.get(key)
            for key in (
                "capture",
                "artifact",
                "type",
                "locale",
                "theme",
                "navigation",
                "pipeline",
                "width",
                "height",
                "duration_seconds",
            )
        }
        # JSON artifacts are data to read, so they get no variable to bind.
        bound = {} if asset["type"] == "json" else {"variable": variable}
        record = {**bound, "src": relative, **record}
        if asset.get("metadata"):
            sidecar = resolve_inside(artifact_root, asset["metadata"])
            record.update(_semantics(sidecar, asset))
            copies.append(
                (sidecar, resolve_inside(destination, f"{ASSET_DIR}/{asset['metadata']}"))
            )
        media.append(record)

    rows = _rows(media)
    warnings = _missing_variables(rows)
    warnings.extend(
        f"Left out {asset['path']}: HyperFrames cannot play it as video"
        for asset in selected
        if _animated_image(asset)
    )
    documents = {
        f"{DATA_DIR}/rows.json": rows,
        f"{DATA_DIR}/variables.json": _declarations(media, rows),
        f"{DATA_DIR}/media.json": media,
    }
    written = [target.relative_to(destination.resolve()).as_posix() for _, target in copies]
    written.extend(documents)
    if not dry_run:
        for source, target in copies:
            publish_atomically(source, target)
        for name, document in documents.items():
            document_path = resolve_inside(destination, name)
            document_path.parent.mkdir(parents=True, exist_ok=True)
            document_path.write_text(
                json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
    return ExportResult(written, rows, warnings)


def _selected_assets(
    artifact_root: Path, captures: list[str], locales: list[str], themes: list[str]
) -> list[dict[str, Any]]:
    if not index_path(artifact_root).is_file():
        raise ConfigurationError(
            f"No asset index at {index_path(artifact_root)}; run aasg capture or aasg render first"
        )
    try:
        indexed = read_index(artifact_root)
    except (OSError, ValueError) as error:
        raise ProcessingError(f"Unreadable asset index: {error}") from error
    selected = [
        asset
        for asset in indexed
        if asset.get("capture") in captures
        and asset.get("locale") in locales
        and asset.get("theme") in themes
    ]
    if not selected:
        raise ConfigurationError("No published assets match the selection")
    return sorted(selected, key=lambda asset: str(asset["path"]))


def _variable_names(config: AasgConfig, assets: list[dict[str, Any]]) -> list[str]:
    """Name each asset the same way in every row, such as walkthrough or home-pixel-8."""
    identities: list[tuple[str, str, str, str]] = []
    for asset in assets:
        capture = config.captures[asset["capture"]]
        artifact = asset["artifact"] if len(capture.artifacts) > 1 else ""
        identities.append(
            (
                asset["capture"],
                artifact,
                asset.get("pipeline") or "",
                # Tells apart two renditions of one pipeline with different file types.
                Path(asset["path"]).suffix.lstrip("."),
            )
        )
    bases = {identity: _identifier("-".join(filter(None, identity[:3]))) for identity in identities}
    names: list[str] = []
    for identity in identities:
        base = bases[identity]
        siblings = [other for other in bases if other[:3] == identity[:3]]
        names.append(f"{base}-{identity[3]}" if len(siblings) > 1 else base)
    owners: dict[str, tuple[str, str, str, str]] = {}
    for name, identity in zip(names, identities, strict=True):
        if name in ROW_FIELDS or owners.setdefault(name, identity) != identity:
            raise ConfigurationError(
                f"Capture, artifact, and pipeline IDs produce an ambiguous variable name: {name!r}"
            )
    return names


def _identifier(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", value)
    return cleaned if re.match(r"[A-Za-z_]", cleaned) else f"_{cleaned}"


def _animated_image(asset: dict[str, Any]) -> bool:
    return asset["type"] == "video" and Path(asset["path"]).suffix.lower() in {".gif", ".webp"}


def _rows(media: list[dict[str, Any]]) -> list[dict[str, str]]:
    """One row per locale, theme, and navigation mode.

    Assets that ignore navigation appear in every row of their locale and theme.
    """
    modes: dict[tuple[str, str], set[str]] = {}
    for item in media:
        modes.setdefault((item["locale"], item["theme"]), set()).add(item["navigation"])
    rows: list[dict[str, str]] = []
    for (locale, theme), found in sorted(modes.items()):
        for navigation in sorted(found - {"ignore"}) or ["ignore"]:
            name = "-".join(part for part in (locale, theme, navigation) if part != "ignore")
            row = {"name": name, "locale": locale, "theme": theme, "navigation": navigation}
            for item in media:
                applies = (
                    item["type"] != "json"
                    and (item["locale"], item["theme"]) == (locale, theme)
                    and item["navigation"] in {navigation, "ignore"}
                )
                if applies and row.setdefault(item["variable"], item["src"]) != item["src"]:
                    raise ConfigurationError(
                        f"Row {name} has two assets named {item['variable']!r}; "
                        "capture again to refresh the asset index"
                    )
            if any(other["name"] == name for other in rows):
                raise ConfigurationError(
                    f"Locale and theme IDs produce the same row name twice: {name!r}"
                )
            rows.append(row)
    return rows


def _missing_variables(rows: list[dict[str, str]]) -> list[str]:
    names = {key for row in rows for key in row}
    return [
        f"Row {row['name']} has no asset for: {', '.join(sorted(names - row.keys()))}; "
        "a render would use the declared default"
        for row in rows
        if names - row.keys()
    ]


def _declarations(media: list[dict[str, Any]], rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Declare every row key, which hyperframes render --strict-variables requires."""
    kinds = {item["variable"]: item["type"] for item in media if item["type"] != "json"}
    declarations = [
        {"id": field, "type": "string", "label": field.title(), "default": rows[0][field]}
        for field in ROW_FIELDS
    ]
    for variable, kind in sorted(kinds.items()):
        declarations.append(
            {
                "id": variable,
                # HyperFrames has no video variable type; a string binds with data-var-src.
                "type": "image" if kind == "image" else "string",
                "label": variable,
                "default": next(row[variable] for row in rows if variable in row),
            }
        )
    return declarations


def _semantics(sidecar: Path, asset: dict[str, Any]) -> dict[str, Any]:
    """Express regions and gestures as percentages of the frame, with times in seconds."""
    try:
        metadata = SemanticMetadata.model_validate_json(sidecar.read_bytes())
    except (OSError, ValueError) as error:
        raise ProcessingError(f"Invalid semantic metadata: {asset['metadata']}") from error
    if metadata.media != Path(asset["path"]).name:
        raise ProcessingError(
            f"Semantic metadata {asset['metadata']} describes {metadata.media!r}, "
            f"not {asset['path']}"
        )
    if not metadata.regions and not metadata.gestures:
        return {}
    space = metadata.coordinate_space
    if space is None:
        width, height = asset.get("width"), asset.get("height")
        if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
            raise ProcessingError(f"No frame size to place regions in: {asset['path']}")
        space = GestureCoordinateSpace(width=width, height=height, origin="top-left")

    def percent(value: int, extent: int) -> float:
        return round(value * 100 / extent, 3)

    def point(value: GesturePoint | TimedGesturePoint) -> dict[str, float]:
        return {"x": percent(value.x, space.width), "y": percent(value.y, space.height)}

    result: dict[str, Any] = {}
    if metadata.regions:
        result["regions"] = {
            name: {
                "x": percent(region.x, space.width),
                "y": percent(region.y, space.height),
                "width": percent(region.width, space.width),
                "height": percent(region.height, space.height),
            }
            for name, region in metadata.regions.items()
        }
    gestures: list[dict[str, Any]] = []
    for event in metadata.gestures:
        gesture: dict[str, Any] = {
            "type": event.type,
            "at_seconds": event.at_ms / 1000,
            # The app acts this long after the cue starts.
            "cue_lead_seconds": event.cue_lead_ms / 1000,
        }
        if isinstance(event, TapGesture):
            gesture |= point(GesturePoint(x=event.x, y=event.y))
        elif isinstance(event, SwipeGesture):
            gesture |= {
                "duration_seconds": event.duration_ms / 1000,
                "from": point(event.from_),
                "to": point(event.to),
            }
        else:
            assert isinstance(event, DragGesture)
            gesture["points"] = [
                {"offset_seconds": item.offset_ms / 1000, **point(item)} for item in event.points
            ]
        gestures.append(gesture)
    if gestures:
        result["gestures"] = gestures
    return result
