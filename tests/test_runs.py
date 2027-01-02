"""Progress reporting, reruns, renders, preflight checks, and interruption handling."""

from __future__ import annotations

import json
import os
import signal
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from conftest import write_config
from PIL import Image
from typer.testing import CliRunner, Result

from aasg.android import CommandResult, Device
from aasg.cli import app

runner = CliRunner()


class FakeGradle:
    """Stand in for supervised commands, writing Test Storage output for passing themes."""

    def __init__(self, root: Path) -> None:
        self.output = root / "app" / "build" / "outputs" / "additional"
        self.failing_themes: set[str] = set()
        self.themes: list[str] = []
        self.on_command: Any = None

    def __call__(self, command: list[str], **kwargs: Any) -> CommandResult:
        if self.on_command:
            self.on_command()
        prefix = "-Pandroid.testInstrumentationRunnerArguments."
        arguments = dict(
            item.removeprefix(prefix).split("=", 1) for item in command if item.startswith(prefix)
        )
        theme = arguments["screenshotTheme"]
        self.themes.append(theme)
        kwargs["log_path"].parent.mkdir(parents=True, exist_ok=True)
        kwargs["log_path"].write_text("log\n")
        if theme in self.failing_themes:
            return CommandResult(1, 0.1)
        destination = self.output / "aasg" / "screenshots" / "en" / f"home-{theme}.png"
        destination.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (8, 8), "red").save(destination)
        # Make each attempt distinct so the output is seen as fresh.
        os.utime(destination, ns=(len(self.themes), len(self.themes)))
        return CommandResult(0, 0.1)


@pytest.fixture
def gradle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeGradle:
    fake = FakeGradle(tmp_path)
    monkeypatch.setattr("aasg.state.user_data_path", lambda _: tmp_path / "state")
    monkeypatch.setattr("aasg.cli.discover_devices", lambda adb: [Device("serial", "device")])
    monkeypatch.setattr(
        "aasg.cli.enrich_device", lambda adb, device: Device(device.serial, "device", api=35)
    )
    monkeypatch.setattr("aasg.capture.run_supervised", fake)
    monkeypatch.setattr("aasg.capture.capture_logcat", lambda *args: None)
    return fake


def invoke(command: str, path: Path, *args: str) -> Result:
    return runner.invoke(app, [command, "--config", str(path), *args])


def capture_all(path: Path, *args: str) -> Result:
    return invoke("capture", path, "--all", "--non-interactive", "--locale", "en", *args)


def manifests(root: Path) -> list[dict[str, Any]]:
    loaded = [
        json.loads(path.read_text())
        for path in (root / "artifacts" / "aasg" / "runs").glob("*/run.json")
    ]
    return sorted(loaded, key=lambda manifest: manifest["started_at"])


def add_rendition(path: Path, pipeline: list[dict[str, object]]) -> None:
    data = yaml.safe_load(path.read_text())
    data["captures"]["home"]["artifacts"][0]["renditions"] = [
        {"publish_dir": "screenshots/framed/{locale}", "pipeline": "framed"}
    ]
    data["pipelines"] = {"framed": {"steps": pipeline}}
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def test_capture_reports_progress_failures_and_reruns_only_failures(
    tmp_path: Path, gradle: FakeGradle
) -> None:
    path = write_config(tmp_path)
    gradle.failing_themes = {"dark"}

    first = capture_all(path, "--theme", "all")

    assert first.exit_code != 0
    assert "[1/2] home-ignore-en-light succeeded" in first.stderr
    assert "[2/2] home-ignore-en-dark failed (0.1s): Instrumentation returned 1" in first.stderr
    assert "home-ignore-en-dark.log" in first.stderr
    assert list((tmp_path / "state" / "selections").glob("*.json"))

    gradle.failing_themes = set()
    gradle.themes.clear()
    second = invoke("capture", path, "--failed")

    assert second.exit_code == 0, second.output
    assert gradle.themes == ["dark"]
    assert manifests(tmp_path)[-1]["planned"] == [
        {"capture": "home", "navigation": "ignore", "locale": "en", "theme": "dark"}
    ]
    third = invoke("capture", path, "--failed", "--json")
    assert third.exit_code == 0
    assert json.loads(third.stdout)["succeeded"] == 0
    assert gradle.themes == ["dark"]


def test_failed_rejects_selection_options_and_needs_a_previous_run(tmp_path: Path) -> None:
    path = write_config(tmp_path)

    with_options = invoke("capture", path, "--failed", "--all")
    without_history = invoke("capture", path, "--failed")

    assert with_options.exit_code != 0
    assert "--failed repeats the last run" in with_options.stderr
    assert without_history.exit_code != 0
    assert "No previous capture run" in without_history.stderr


def test_render_republishes_staged_captures_without_a_device(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path)
    add_rendition(path, [{"type": "resize", "width": 4, "height": 4}])
    assert capture_all(path, "--theme", "light").exit_code == 0
    framed = tmp_path / "artifacts" / "screenshots" / "framed" / "en" / "home-light.png"
    assert Image.open(framed).size == (4, 4)

    add_rendition(path, [{"type": "resize", "width": 2, "height": 2}])
    monkeypatch.setattr("aasg.cli.discover_devices", lambda adb: pytest.fail("used a device"))
    planned = invoke("render", path, "--dry-run")
    assert planned.exit_code == 0, planned.output
    assert Image.open(framed).size == (4, 4)
    rendered = invoke("render", path)

    assert rendered.exit_code == 0, rendered.output
    assert Image.open(framed).size == (2, 2)
    latest = manifests(tmp_path)[-1]
    assert latest["kind"] == "render"
    assert latest["source_run"] == manifests(tmp_path)[0]["run_id"]
    # A render is itself renderable by ID.
    assert invoke("render", path, latest["run_id"]).exit_code == 0


def test_render_rejects_runs_outside_the_log_root(tmp_path: Path) -> None:
    path = write_config(tmp_path)

    result = invoke("render", path, "../../..")

    assert result.exit_code != 0
    assert "escapes declared root" in result.stderr


def test_missing_frame_fails_before_any_capture(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(
        tmp_path,
        {"frame_sources": {"pack": {"kind": "local", "root": "frames", "license": "CC0"}}},
    )
    add_rendition(path, [{"type": "device_frame", "source": "pack", "frame": "phone"}])

    result = capture_all(path, "--theme", "light")

    assert result.exit_code != 0
    assert "Frame pack/phone" in result.stderr
    assert gradle.themes == []
    assert not (tmp_path / "artifacts").exists()


def test_sigterm_stops_the_run_and_keeps_a_rerunnable_manifest(
    tmp_path: Path, gradle: FakeGradle
) -> None:
    path = write_config(tmp_path)
    previous = signal.getsignal(signal.SIGTERM)
    gradle.on_command = lambda: os.kill(os.getpid(), signal.SIGTERM)

    result = capture_all(path, "--theme", "all")

    assert result.exit_code == 130
    assert signal.getsignal(signal.SIGTERM) == previous
    latest = manifests(tmp_path)[-1]
    assert latest["interrupted"] is True
    assert latest["result"] == {"succeeded": 0, "failed": 1, "exit_code": 130}
    assert [variant["error"] for variant in latest["variants"]] == ["Interrupted"]
    gradle.on_command = None
    assert invoke("capture", path, "--failed").exit_code == 0
    assert gradle.themes == ["light", "dark"]


def test_interrupted_preparation_persists_a_manifest(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["android"]["prepare_tasks"] = [":app:assembleDebug"]
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    gradle.on_command = lambda: os.kill(os.getpid(), signal.SIGTERM)

    result = capture_all(path, "--theme", "light")

    assert result.exit_code == 130
    assert manifests(tmp_path)[-1]["result"]["exit_code"] == 130


def test_sigterm_during_setup_finalizes_the_manifest(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["captures"]["home"]["navigation"] = "gestural"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    monkeypatch.setattr(
        "aasg.capture.active_user", lambda *args: os.kill(os.getpid(), signal.SIGTERM)
    )

    result = capture_all(path, "--theme", "light")

    assert result.exit_code == 130
    latest = manifests(tmp_path)[-1]
    assert latest["interrupted"] is True
    assert latest["result"]["exit_code"] == 130
    assert gradle.themes == []


def test_sigterm_during_render_finalizes_the_manifest(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path)
    assert capture_all(path, "--theme", "light").exit_code == 0
    monkeypatch.setattr(
        "aasg.capture.publish_atomically", lambda *args: os.kill(os.getpid(), signal.SIGTERM)
    )

    result = invoke("render", path)

    assert result.exit_code == 130
    latest = manifests(tmp_path)[-1]
    assert latest["result"] == {"succeeded": 0, "failed": 1, "exit_code": 130}
    assert [variant["error"] for variant in latest["variants"]] == ["Interrupted"]


@pytest.mark.parametrize("locale", ["fr", "../../../.."])
def test_render_rejects_variants_that_are_not_configured(
    tmp_path: Path, gradle: FakeGradle, locale: str
) -> None:
    path = write_config(tmp_path)
    assert capture_all(path, "--theme", "light").exit_code == 0
    run_id = manifests(tmp_path)[-1]["run_id"]
    manifest_path = tmp_path / "artifacts" / "aasg" / "runs" / run_id / "run.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["planned"][0]["locale"] = locale
    # Give the edited key a staged directory so it reaches the configuration check.
    staged = manifest_path.parent / "staging" / "home" / "ignore" / locale / "light" / "raw"
    staged.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest))

    result = invoke("render", path, run_id, "--json")

    assert result.exit_code != 0
    assert "is no longer configured" in result.stderr
    assert json.loads(result.stdout)["failed"] == 1


def test_failed_rejects_variants_removed_from_the_configuration(
    tmp_path: Path, gradle: FakeGradle
) -> None:
    path = write_config(tmp_path)
    gradle.failing_themes = {"dark"}
    capture_all(path, "--theme", "all")
    data = yaml.safe_load(path.read_text())
    del data["variants"]["themes"]["dark"]
    path.write_text(yaml.safe_dump(data, sort_keys=False))

    result = invoke("capture", path, "--failed")

    assert result.exit_code != 0
    assert "no longer configured: home-ignore-en-dark" in result.stderr


def test_missing_encoder_fails_before_any_capture(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path)
    add_rendition(path, [{"type": "resize", "width": 4, "height": 4}])
    monkeypatch.setattr("aasg.preflight.shutil.which", lambda _: None)

    result = capture_all(path, "--theme", "light")

    assert result.exit_code != 0
    assert "ffprobe is missing" in result.stderr
    assert "ffmpeg missing" in result.stderr
    assert gradle.themes == []


def test_render_skips_variants_without_staged_media(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    gradle.failing_themes = {"dark"}
    capture_all(path, "--theme", "all")

    result = invoke("render", path, "--json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["succeeded"] == 1


def test_failed_reruns_only_the_failed_navigation_modes(tmp_path: Path, gradle: FakeGradle) -> None:
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["captures"]["home"]["navigation"] = "all"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    planned = capture_all(path, "--theme", "light", "--navigation", "all", "--dry-run")
    assert planned.exit_code == 0, planned.output
    run_root = next((tmp_path / "artifacts" / "aasg" / "runs").iterdir())
    manifest = json.loads((run_root / "run.json").read_text())
    # Turn the planned matrix into a real run in which only gesture navigation succeeded.
    manifest["dry_run"] = False
    manifest["variants"] = [{**manifest["planned"][0], "status": "succeeded"}]
    (run_root / "run.json").write_text(json.dumps(manifest))

    result = invoke("capture", path, "--failed", "--dry-run")

    assert result.exit_code == 0, result.output
    assert [key["navigation"] for key in manifests(tmp_path)[-1]["planned"]] == ["three-button"]


def test_missing_ffprobe_alone_fails_before_any_capture(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path)
    monkeypatch.setattr(
        "aasg.preflight.shutil.which",
        lambda name: None if name == "ffprobe" else f"/bin/{name}",
    )

    result = capture_all(path, "--theme", "light")

    assert result.exit_code != 0
    assert "ffprobe is missing" in result.stderr
    assert "FFmpeg encoders" not in result.stderr
    assert gradle.themes == []


def test_single_missing_encoder_fails_before_any_capture(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path)
    add_rendition(path, [{"type": "resize", "width": 4, "height": 4}])
    data = yaml.safe_load(path.read_text())
    data["captures"]["home"]["artifacts"][0]["renditions"][0]["extension"] = ".jpg"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    monkeypatch.setattr("aasg.preflight.shutil.which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(
        "aasg.preflight.subprocess.run",
        lambda command, **_: subprocess.CompletedProcess(command, 0, " V....D png  PNG\n", ""),
    )

    result = capture_all(path, "--theme", "light")

    assert result.exit_code != 0
    assert "required: mjpeg, png; missing: mjpeg" in result.stderr
    assert gradle.themes == []


def test_render_checks_prerequisites_before_publishing(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path)
    assert capture_all(path, "--theme", "light").exit_code == 0
    monkeypatch.setattr("aasg.preflight.shutil.which", lambda _: None)

    result = invoke("render", path)

    assert result.exit_code != 0
    assert "ffprobe is missing" in result.stderr
    assert [manifest["kind"] for manifest in manifests(tmp_path)] == ["capture"]


@pytest.mark.parametrize("stop_in", ["publish", "report"])
def test_interrupted_render_keeps_published_assets(
    tmp_path: Path, gradle: FakeGradle, monkeypatch: pytest.MonkeyPatch, stop_in: str
) -> None:
    path = write_config(tmp_path)
    assert capture_all(path, "--theme", "all").exit_code == 0

    def stop() -> None:
        os.kill(os.getpid(), signal.SIGTERM)

    if stop_in == "publish":
        calls: list[object] = []

        def publish(source: Path, destination: Path) -> None:
            calls.append(destination)
            if len(calls) == 2:
                stop()

        monkeypatch.setattr("aasg.capture.publish_atomically", publish)
    else:
        monkeypatch.setattr("aasg.capture.CaptureRunner._report_result", lambda *args: stop())

    result = invoke("render", path)

    assert result.exit_code == 130
    latest = manifests(tmp_path)[-1]
    assert latest["kind"] == "render"
    assert latest["result"]["exit_code"] == 130
    assert latest["result"]["succeeded"] == 1
    assert latest["assets"] == ["artifacts/screenshots/raw/en/home-light.png"]
    assert len(latest["variants"]) == (2 if stop_in == "publish" else 1)
