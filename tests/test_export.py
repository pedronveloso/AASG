"""HyperFrames export."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from conftest import write_config
from test_runs import FakeGradle, add_rendition, capture_all, gradle, runner

from aasg.cli import app

__all__ = ["gradle"]  # re-exported pytest fixture


def export(path: Path, destination: Path, *args: str) -> Any:
    command = ["export", "hyperframes", str(destination), "--config", str(path), *args]
    return runner.invoke(app, command)


def read(destination: Path, name: str) -> Any:
    return json.loads((destination / "aasg" / name).read_text())


def test_export_writes_assets_rows_and_variables(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    add_rendition(path, [{"type": "resize", "width": 16, "height": 12}])
    assert capture_all(path).exit_code == 0
    video = tmp_path / "video"
    video.mkdir()

    result = export(path, video, "--json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["rows"] == 2
    dark, light = read(video, "rows.json")
    assert light == {
        "name": "en-light",
        "locale": "en",
        "theme": "light",
        "navigation": "ignore",
        "home": "assets/aasg/screenshots/raw/en/home-light.png",
        "home-framed": "assets/aasg/screenshots/framed/en/home-light.png",
    }
    assert dark["name"] == "en-dark"
    assert (video / light["home"]).is_file()
    declared = {item["id"]: item["type"] for item in read(video, "variables.json")}
    # --strict-variables rejects any undeclared row key.
    assert set(declared) == set(light)
    assert declared["home"] == "image"


def test_export_expresses_gestures_as_percentages(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    assert capture_all(path, "--theme", "light").exit_code == 0
    # Stand in for a recording with a timeline: attach a sidecar to the indexed asset.
    artifacts = tmp_path / "artifacts"
    index = json.loads((artifacts / "aasg-index.json").read_text())
    index["assets"][0]["metadata"] = "screenshots/raw/en/home-light.metadata.json"
    (artifacts / "aasg-index.json").write_text(json.dumps(index))
    (artifacts / index["assets"][0]["metadata"]).write_text(
        json.dumps(
            {
                "schema": 2,
                "media": "home-light.png",
                "coordinate_space": {"width": 100, "height": 200, "origin": "top-left"},
                "regions": {"title": {"x": 10, "y": 20, "width": 50, "height": 40}},
                "gestures": [
                    {"type": "tap", "at_ms": 500, "x": 25, "y": 150},
                    {
                        "type": "swipe",
                        "at_ms": 900,
                        "duration_ms": 300,
                        "from": {"x": 90, "y": 100},
                        "to": {"x": 10, "y": 100},
                    },
                    {
                        "type": "drag",
                        "at_ms": 1500,
                        "points": [
                            {"offset_ms": 0, "x": 0, "y": 0},
                            {"offset_ms": 200, "x": 50, "y": 100},
                        ],
                    },
                ],
            }
        )
    )
    video = tmp_path / "video"
    video.mkdir()

    result = export(path, video)

    assert result.exit_code == 0, result.output
    (item,) = read(video, "media.json")
    assert (item["width"], item["height"], item["duration_seconds"]) == (8, 8, None)
    assert (video / "assets/aasg/screenshots/raw/en/home-light.metadata.json").is_file()
    assert item["regions"]["title"] == {"x": 10.0, "y": 10.0, "width": 50.0, "height": 20.0}
    tap, swipe, drag = item["gestures"]
    assert (tap["at_seconds"], tap["x"], tap["y"]) == (0.5, 25.0, 75.0)
    assert swipe["from"] == {"x": 90.0, "y": 50.0}
    assert drag["points"][1] == {"offset_seconds": 0.2, "x": 50.0, "y": 50.0}


def test_export_dry_run_writes_nothing(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    assert capture_all(path).exit_code == 0
    video = tmp_path / "video"
    video.mkdir()

    result = export(path, video, "--dry-run", "--theme", "dark", "--json")

    assert result.exit_code == 0
    assert "aasg/rows.json" in json.loads(result.stdout)["files"]
    assert list(video.iterdir()) == []


def test_export_warns_when_a_row_lacks_an_asset(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    assert capture_all(path).exit_code == 0
    (tmp_path / "artifacts/screenshots/raw/en/home-dark.png").unlink()
    data = json.loads((tmp_path / "artifacts/aasg-index.json").read_text())
    dark = data["assets"][0]
    other = tmp_path / "artifacts/screenshots/raw/en/other-dark.png"
    other.write_bytes(b"other")
    dark.update(path="screenshots/raw/en/other-dark.png", artifact="other", pipeline="alt")
    dark["sha256"] = hashlib.sha256(b"other").hexdigest()
    (tmp_path / "artifacts/aasg-index.json").write_text(json.dumps(data))
    video = tmp_path / "video"
    video.mkdir()

    result = export(path, video, "--json")

    assert result.exit_code == 0, result.output
    assert len(json.loads(result.stdout)["warnings"]) == 2


def test_export_refuses_changed_assets_and_missing_inputs(
    tmp_path: Path, gradle: FakeGradle
) -> None:
    path = write_config(tmp_path)
    video = tmp_path / "video"
    video.mkdir()
    missing_index = export(path, video, "--json")
    assert missing_index.exit_code == 2
    assert "No asset index" in json.loads(missing_index.stdout)["error"]["message"]

    assert capture_all(path).exit_code == 0
    assert export(path, tmp_path / "nowhere").exit_code == 2
    (tmp_path / "artifacts/screenshots/raw/en/home-dark.png").write_bytes(b"changed")

    result = export(path, video)

    assert result.exit_code == 5
    assert list(video.iterdir()) == []


def test_export_rejects_ambiguous_variable_names(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["captures"]["locale"] = data["captures"].pop("home")
    del data["variants"]["groups"]
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    asset = {"path": "a.png", "capture": "locale", "artifact": "home", "type": "image"}
    asset |= {"locale": "en", "theme": "light", "navigation": "ignore"}
    (artifacts / "aasg-index.json").write_text(json.dumps({"schema": 1, "assets": [asset]}))

    result = export(path, tmp_path)

    assert result.exit_code == 2
    assert "ambiguous variable name" in result.stderr


def test_export_rejects_row_names_that_would_overwrite_each_other(tmp_path: Path) -> None:
    variants = {"locales": {"a-b": "A", "a": "B"}, "themes": {"c": "C", "b-c": "D"}}
    path = write_config(tmp_path, {"variants": variants})
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    assets = []
    for number, (locale, theme) in enumerate((("a-b", "c"), ("a", "b-c"))):
        (artifacts / f"{number}.png").write_bytes(b"x")
        asset = {"path": f"{number}.png", "capture": "home", "artifact": "home", "type": "image"}
        asset |= {"locale": locale, "theme": theme, "navigation": "ignore"}
        asset["sha256"] = hashlib.sha256(b"x").hexdigest()
        assets.append(asset)
    (artifacts / "aasg-index.json").write_text(json.dumps({"schema": 1, "assets": assets}))

    result = export(path, tmp_path)

    assert result.exit_code == 2
    assert "same row name" in result.stderr


def index_assets(tmp_path: Path, *assets: dict[str, Any]) -> None:
    """Index hand-written assets, creating each file with its checksum."""
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir(exist_ok=True)
    entries = []
    for asset in assets:
        (artifacts / asset["path"]).write_bytes(b"x")
        entry = {"capture": "home", "artifact": "home", "type": "image", "locale": "en"}
        entry |= {"theme": "light", "navigation": "ignore"}
        entry["sha256"] = hashlib.sha256(b"x").hexdigest()
        entries.append(entry | asset)
    (artifacts / "aasg-index.json").write_text(json.dumps({"schema": 1, "assets": entries}))


def test_export_selects_capture_groups_and_keeps_other_files(
    tmp_path: Path, gradle: FakeGradle
) -> None:
    path = write_config(tmp_path)
    assert capture_all(path).exit_code == 0
    video = tmp_path / "video"
    video.mkdir()
    (video / "index.html").write_text("keep")

    result = export(path, video, "--capture", "screenshots")

    assert result.exit_code == 0, result.output
    assert "Exported 5 file(s)" in result.stderr
    assert (video / "index.html").read_text() == "keep"


def test_export_places_schema_1_regions_using_the_asset_size(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    asset = {"path": "a.png", "width": 100, "height": 200, "metadata": "a.metadata.json"}
    index_assets(tmp_path, asset)
    sidecar = {"schema": 1, "media": "a.png"}
    sidecar["regions"] = {"title": {"x": 10, "y": 20, "width": 50, "height": 40}}
    (tmp_path / "artifacts/a.metadata.json").write_text(json.dumps(sidecar))

    result = export(path, tmp_path)

    assert result.exit_code == 0, result.output
    (item,) = read(tmp_path, "media.json")
    assert item["regions"]["title"] == {"x": 10.0, "y": 10.0, "width": 50.0, "height": 20.0}


@pytest.mark.parametrize(
    ("media", "message"), [("b.png", "describes 'b.png'"), ("a.png", "No frame size")]
)
def test_export_rejects_sidecars_it_cannot_place(tmp_path: Path, media: str, message: str) -> None:
    path = write_config(tmp_path)
    index_assets(tmp_path, {"path": "a.png", "metadata": "a.metadata.json"})
    sidecar = {"schema": 1, "media": media}
    sidecar["regions"] = {"title": {"x": 1, "y": 1, "width": 1, "height": 1}}
    (tmp_path / "artifacts/a.metadata.json").write_text(json.dumps(sidecar))

    result = export(path, tmp_path)

    assert result.exit_code == 5
    assert message in result.stderr


def test_export_gives_json_artifacts_no_variable(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    index_assets(tmp_path, {"path": "a.png"}, {"path": "data.json", "type": "json"})
    data = json.loads((tmp_path / "artifacts/aasg-index.json").read_text())
    data["assets"][1]["artifact"] = "data"
    (tmp_path / "artifacts/aasg-index.json").write_text(json.dumps(data))

    result = export(path, tmp_path)

    assert result.exit_code == 0, result.output
    image, document = read(tmp_path, "media.json")
    assert "variable" in image
    assert "variable" not in document
    assert (tmp_path / "assets/aasg/data.json").is_file()


def test_export_rejects_two_assets_for_one_variable(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    index_assets(tmp_path, {"path": "a.png"}, {"path": "b.png", "navigation": "gesture"})

    result = export(path, tmp_path)

    assert result.exit_code == 2
    assert "two assets named" in result.stderr


def test_export_leaves_out_animated_images_that_cannot_play_as_video(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    clip = {"type": "video", "pipeline": "small"}
    index_assets(
        tmp_path,
        {"path": "a.mp4", "type": "video"},
        {"path": "a.gif", **clip},
        {"path": "a.webp", **clip},
        {"path": "b.webp"},
    )

    (tmp_path / "project").mkdir()

    result = export(path, tmp_path / "project")

    assert result.exit_code == 0, result.stderr
    assets = tmp_path / "project" / "assets" / "aasg"
    assert not (assets / "a.gif").exists() and not (assets / "a.webp").exists()
    assert (assets / "a.mp4").exists() and (assets / "b.webp").exists()
    assert "Left out a.gif" in result.stdout + result.stderr
