"""Published asset index, metadata sidecars, and machine-readable CLI output."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from conftest import write_config
from test_runs import FakeGradle, add_rendition, capture_all, gradle, invoke, runner

from aasg.android import CommandResult
from aasg.cli import app
from aasg.index import read_index as load_index

__all__ = ["gradle"]  # re-exported pytest fixture


def read_index(root: Path) -> list[dict[str, Any]]:
    data = json.loads((root / "artifacts" / "aasg-index.json").read_text())
    assert data["schema"] == 1
    return list(data["assets"])


def test_index_lists_sources_and_renditions_with_dimensions(
    tmp_path: Path, gradle: FakeGradle
) -> None:
    path = write_config(tmp_path)
    add_rendition(path, [{"type": "resize", "width": 16, "height": 12}])

    result = capture_all(path, "--theme", "light", "--json")

    assert result.exit_code == 0, result.output
    framed, raw = read_index(tmp_path)
    assert framed["path"] == "screenshots/framed/en/home-light.png"
    assert (framed["pipeline"], framed["width"], framed["height"]) == ("framed", 16, 12)
    assert raw["path"] == "screenshots/raw/en/home-light.png"
    assert (raw["capture"], raw["locale"], raw["theme"]) == ("home", "en", "light")
    assert (raw["pipeline"], raw["width"], raw["duration_seconds"]) == (None, 8, None)


def test_partial_runs_keep_other_variants_and_drop_missing_files(
    tmp_path: Path, gradle: FakeGradle
) -> None:
    path = write_config(tmp_path)
    assert capture_all(path).exit_code == 0

    assert capture_all(path, "--theme", "dark").exit_code == 0
    assert [asset["theme"] for asset in read_index(tmp_path)] == ["dark", "light"]

    (tmp_path / "artifacts/screenshots/raw/en/home-light.png").unlink()
    assert capture_all(path, "--theme", "dark").exit_code == 0
    assert [asset["theme"] for asset in read_index(tmp_path)] == ["dark"]


def test_missing_sidecars_are_unlisted(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    assert capture_all(path).exit_code == 0
    index = tmp_path / "artifacts" / "aasg-index.json"
    data = json.loads(index.read_text())
    data["assets"][1]["metadata"] = "screenshots/raw/en/gone.metadata.json"
    index.write_text(json.dumps(data))

    assert capture_all(path, "--theme", "dark").exit_code == 0

    assert [asset["metadata"] for asset in read_index(tmp_path)] == [None, None]


def test_rebuild_warning_survives_a_failed_publication(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path)
    index = tmp_path / "artifacts" / "aasg-index.json"
    index.parent.mkdir(parents=True)
    index.write_text("{")

    def fail(source: Path, destination: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("aasg.capture.publish_atomically", fail)

    result = capture_all(path, "--theme", "light")

    assert result.exit_code != 0
    assert "Rebuilt the unreadable asset index" in result.stderr


def test_index_with_duplicate_paths_is_rejected(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    assert capture_all(path, "--theme", "light").exit_code == 0
    index = tmp_path / "artifacts" / "aasg-index.json"
    data = json.loads(index.read_text())
    data["assets"] *= 2
    index.write_text(json.dumps(data))

    with pytest.raises(ValueError, match="duplicate paths"):
        load_index(tmp_path / "artifacts")


def test_unreadable_index_is_rebuilt_with_a_warning(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    index = tmp_path / "artifacts" / "aasg-index.json"
    index.parent.mkdir(parents=True)
    index.write_text("{")

    result = capture_all(path, "--theme", "light")

    assert result.exit_code == 0
    assert "Rebuilt the unreadable asset index" in result.stderr
    assert len(read_index(tmp_path)) == 1


def test_dry_run_writes_no_index(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)

    result = capture_all(path, "--dry-run", "--json")

    assert result.exit_code == 0
    assert json.loads(result.stdout)["index"] is None
    assert not (tmp_path / "artifacts" / "aasg-index.json").exists()


def test_metadata_is_published_beside_its_media(tmp_path: Path, monkeypatch: Any) -> None:
    fake = FakeGradle(tmp_path)

    def with_metadata(command: list[str], **kwargs: Any) -> Any:
        result = fake(command, **kwargs)
        shot = fake.output / "aasg/screenshots/en/home-light.png"
        shot.with_suffix(".metadata.json").write_text(
            json.dumps({"schema": 1, "media": "home-light.png", "regions": {}})
        )
        return result

    monkeypatch.setattr("aasg.state.user_data_path", lambda _: tmp_path / "state")
    monkeypatch.setattr("aasg.cli.discover_devices", lambda adb: [_device()])
    monkeypatch.setattr("aasg.cli.enrich_device", lambda adb, device: _device())
    monkeypatch.setattr("aasg.capture.run_supervised", with_metadata)
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["captures"]["home"]["artifacts"][0]["metadata"] = True
    # A navigation suffix makes the published name differ from the source name.
    data["captures"]["home"]["artifacts"][0]["publish_dir"] = "published/{locale}"
    path.write_text(yaml.safe_dump(data, sort_keys=False))

    result = capture_all(path, "--theme", "light", "--json")

    assert result.exit_code == 0, result.output
    sidecar = tmp_path / "artifacts/published/en/home-light.metadata.json"
    assert json.loads(sidecar.read_text())["media"] == "home-light.png"
    assert read_index(tmp_path)[0]["metadata"] == "published/en/home-light.metadata.json"
    render = invoke("render", path, "--json")
    assert render.exit_code == 0, render.output


def _device() -> Any:
    from aasg.android import Device

    return Device("serial", "device", api=35)


def test_capture_json_reports_each_variant_with_reason_and_log(
    tmp_path: Path, gradle: FakeGradle
) -> None:
    gradle.failing_themes = {"dark"}
    path = write_config(tmp_path)

    result = capture_all(path, "--json", "--verbose")

    assert result.exit_code == 4
    summary = json.loads(result.stdout)
    assert summary["exit_code"] == 4
    assert Path(summary["manifest"]).is_file()
    light, dark = summary["variants"]
    assert light["assets"] == ["artifacts/screenshots/raw/en/home-light.png"]
    assert dark["status"] == "failed"
    assert "Instrumentation returned 1" in dark["error"]
    assert Path(dark["log"]).is_file()
    assert dark["assets"] == []


def test_commands_report_errors_as_json(tmp_path: Path) -> None:
    missing = tmp_path / "aasg.yaml"
    for arguments in (
        ["config", "validate"],
        ["capture", "--all", "--non-interactive"],
        ["render"],
        ["list"],
        ["frames", "list", "any"],
    ):
        result = runner.invoke(app, [*arguments, "--config", str(missing), "--json"])

        assert result.exit_code == 2, arguments
        error = json.loads(result.stdout)["error"]
        assert error["type"] == "ConfigurationError"
        assert error["exit_code"] == 2


def test_list_describes_the_configured_matrix(tmp_path: Path) -> None:
    path = write_config(tmp_path)

    result = invoke("list", path, "--json")

    assert result.exit_code == 0
    listing = json.loads(result.stdout)
    assert listing["captures"][0]["id"] == "home"
    assert listing["captures"][0]["locales"] == ["en", "es"]
    assert listing["groups"] == {"screenshots": ["home"]}
    assert listing["index"].endswith("aasg-index.json")
    assert "home" in invoke("list", path).stdout


def test_schema_command_prints_the_documented_schema() -> None:
    result = runner.invoke(app, ["schema"])

    assert result.exit_code == 0
    schema = json.loads(result.stdout)
    assert schema["$id"] == "urn:aasg:configuration:schema:10"
    assert schema["properties"]["captures"]["description"]
    bundled = Path(__file__).parents[1] / "android-studio-plugin/src/main/resources/schemas"
    assert schema == json.loads((bundled / "aasg.schema.json").read_text())


def test_closed_prompt_is_reported_as_a_usage_error(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)

    result = invoke("capture", path, "--json", "--dry-run")

    assert result.exit_code == 2
    assert "--non-interactive" in json.loads(result.stdout)["error"]["message"]


def test_index_entries_outside_the_artifact_root_are_not_kept(
    tmp_path: Path, gradle: FakeGradle
) -> None:
    path = write_config(tmp_path)
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (tmp_path / "secret.png").write_bytes(b"x")
    escaped = {"path": "../secret.png", "capture": "home", "locale": "es"}
    (artifacts / "aasg-index.json").write_text(json.dumps({"schema": 1, "assets": [escaped]}))

    result = capture_all(path, "--theme", "light")

    assert result.exit_code == 0
    assert [asset["path"] for asset in read_index(tmp_path)] == [
        "screenshots/raw/en/home-light.png"
    ]


def test_failed_publication_unlists_the_variant(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: Any
) -> None:
    path = write_config(tmp_path)
    assert capture_all(path).exit_code == 0

    def refuse(source: Path, destination: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("aasg.capture.publish_atomically", refuse)

    result = capture_all(path, "--theme", "dark")

    assert result.exit_code != 0
    assert [asset["theme"] for asset in read_index(tmp_path)] == ["light"]


def test_preparation_failure_is_reported_at_the_top_level(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: Any
) -> None:
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["android"]["prepare_tasks"] = [":app:assemble"]
    path.write_text(yaml.safe_dump(data, sort_keys=False))

    def broken(command: list[str], **kwargs: Any) -> CommandResult:
        return CommandResult(1, 0.1)

    monkeypatch.setattr("aasg.capture.run_supervised", broken)

    result = capture_all(path, "--json")

    error = json.loads(result.stdout)["error"]
    assert error["exit_code"] == 4
    assert error["log"].endswith("prepare.log")


def test_invalid_sidecar_fails_a_variant_without_renditions(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: Any
) -> None:
    def with_bad_metadata(command: list[str], **kwargs: Any) -> CommandResult:
        result = gradle(command, **kwargs)
        shot = gradle.output / "aasg/screenshots/en/home-light.png"
        shot.with_suffix(".metadata.json").write_text("{}")
        return result

    monkeypatch.setattr("aasg.capture.run_supervised", with_bad_metadata)
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["captures"]["home"]["artifacts"][0]["metadata"] = True
    path.write_text(yaml.safe_dump(data, sort_keys=False))

    result = capture_all(path, "--theme", "light", "--json")

    assert result.exit_code == 4
    assert "Invalid semantic metadata" in json.loads(result.stdout)["variants"][0]["error"]
