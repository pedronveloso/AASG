from __future__ import annotations

import copy
import json
import subprocess
import tomllib
from io import StringIO
from pathlib import Path

import yaml
from conftest import write_config
from rich.console import Console
from typer.testing import CliRunner

from aasg import __version__
from aasg.android import Device, NavigationState
from aasg.capture import CaptureOutcome
from aasg.cli import _prompt_many, app
from aasg.config import load_config
from aasg.preflight import required_render_encoders

runner = CliRunner()


def configure_navigation(path: Path, policy: str) -> None:
    data = yaml.safe_load(path.read_text())
    capture = data["captures"]["home"]
    capture["navigation"] = policy
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def test_version_option() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == __version__


def test_package_versions_are_synchronized() -> None:
    root = Path(__file__).parents[1]
    pyproject = root / "pyproject.toml"
    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    packages = [
        package
        for package in lock["package"]
        if package["name"] == "android-automated-screengrabs"
        and package.get("source") == {"editable": "."}
    ]
    testkit_properties = dict(
        line.split("=", maxsplit=1)
        for line in (root / "android-testkit" / "gradle.properties").read_text().splitlines()
        if line and not line.startswith("#")
    )
    testkit_build = (root / "android-testkit" / "build.gradle.kts").read_text(encoding="utf-8")

    assert len(packages) == 1
    assert (
        project["version"]
        == packages[0]["version"]
        == testkit_properties["VERSION_NAME"]
        == __version__
    )
    assert 'groupId = "io.github.pedronveloso"' in testkit_build


def test_config_validate(tmp_path: Path) -> None:
    path = write_config(tmp_path)

    result = runner.invoke(app, ["config", "validate", "--config", str(path)])

    assert result.exit_code == 0
    assert "Valid schema 10" in result.output


def test_init_creates_valid_starter_configuration(tmp_path: Path) -> None:
    path = tmp_path / "aasg.yaml"

    assert runner.invoke(app, ["init", str(path)]).exit_code == 0
    assert load_config(path).schema_version == 10
    result = runner.invoke(app, ["config", "validate", "--config", str(path)])

    assert result.exit_code == 0
    assert "Valid schema 10" in result.output


def test_config_validate_reports_malformed_template_as_usage_error(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["captures"]["home"]["artifacts"][0]["publish_dir"] = "screenshots/{locale"
    path.write_text(yaml.safe_dump(data, sort_keys=False))

    result = runner.invoke(app, ["config", "validate", "--config", str(path)])

    assert result.exit_code == 2
    assert "Malformed template: 'screenshots/{locale'" in result.output


def test_capture_picker_styles_title_and_description(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    config = load_config(write_config(tmp_path))
    output = StringIO()
    monkeypatch.setattr(
        "aasg.cli.console",
        Console(file=output, force_terminal=True, color_system="standard"),
    )
    monkeypatch.setattr("aasg.cli.typer.prompt", lambda *args, **kwargs: "all")

    assert _prompt_many("Captures", config.captures) == ["home"]
    assert "\x1b[1mHome\x1b[0m" in output.getvalue()
    assert "\x1b[2m     Note list with pinned notes\x1b[0m" in output.getvalue()


def test_variant_picker_displays_configured_string_labels(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    output = StringIO()
    monkeypatch.setattr("aasg.cli.console", Console(file=output, color_system=None))
    monkeypatch.setattr("aasg.cli.typer.prompt", lambda *args, **kwargs: "all")

    assert _prompt_many("Locales", {"en": "English", "pt-BR": "Portuguese (Brazil)"}) == [
        "en",
        "pt-BR",
    ]
    assert _prompt_many("Themes", {"light": "Light", "dark": "Dark"}) == ["light", "dark"]
    assert _prompt_many("Navigation", {"gestural": "Gesture navigation"}) == ["gestural"]
    text = output.getvalue()
    assert "1) en — English" in text
    assert "2) pt-BR — Portuguese (Brazil)" in text
    assert "1) light — Light" in text
    assert "2) dark — Dark" in text
    assert "1) gestural — Gesture navigation" in text


def test_init_refuses_to_overwrite_with_usage_exit(tmp_path: Path) -> None:
    path = tmp_path / "aasg.yaml"

    assert runner.invoke(app, ["init", str(path)]).exit_code == 0
    result = runner.invoke(app, ["init", str(path)])

    assert result.exit_code == 2
    assert "Refusing to overwrite" in result.output


def test_capture_prints_relative_planned_asset_paths(tmp_path: Path) -> None:
    path = write_config(tmp_path)

    result = runner.invoke(
        app,
        [
            "capture",
            "home",
            "--config",
            str(path),
            "--device",
            "dry-run",
            "--locale",
            "en",
            "--theme",
            "light",
            "--non-interactive",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert "Planned assets:" in result.output
    assert "artifacts/screenshots/raw/en/home-light.png" in result.output


def test_show_taps_is_not_an_interactive_capture_choice(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["captures"]["home"]["artifacts"][0]["type"] = "video"
    path.write_text(yaml.safe_dump(data, sort_keys=False))

    result = runner.invoke(
        app,
        [
            "capture",
            "home",
            "--config",
            str(path),
            "--locale",
            "en",
            "--theme",
            "light",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert "Show taps" not in result.output


def test_capture_json_includes_relative_asset_paths(tmp_path: Path) -> None:
    path = write_config(tmp_path)

    result = runner.invoke(
        app,
        [
            "capture",
            "home",
            "--config",
            str(path),
            "--device",
            "dry-run",
            "--locale",
            "en",
            "--theme",
            "light",
            "--non-interactive",
            "--dry-run",
            "--json",
        ],
    )

    assert result.exit_code == 0
    assert json.loads(result.stdout)["assets"] == ["artifacts/screenshots/raw/en/home-light.png"]


def test_all_navigation_capture_prompts_once_and_allows_both_modes(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    configure_navigation(path, "all")

    result = runner.invoke(
        app,
        [
            "capture",
            "home",
            "--config",
            str(path),
            "--locale",
            "en",
            "--theme",
            "light",
            "--dry-run",
        ],
        input="all\n",
    )

    assert result.exit_code == 0
    assert result.output.count("Navigation") == 1
    assert "home-light-gestural.png" in result.output
    assert "home-light-three-button.png" in result.output


def test_non_interactive_all_navigation_defaults_to_both_modes(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    configure_navigation(path, "all")

    result = runner.invoke(
        app,
        [
            "capture",
            "home",
            "--config",
            str(path),
            "--locale",
            "en",
            "--theme",
            "light",
            "--non-interactive",
            "--dry-run",
            "--json",
        ],
    )

    assets = json.loads(result.stdout)["assets"]
    assert result.exit_code == 0
    assert assets == [
        "artifacts/screenshots/raw/en/home-light-gestural.png",
        "artifacts/screenshots/raw/en/home-light-three-button.png",
    ]


def test_fixed_navigation_does_not_prompt_and_rejects_navigation_flag(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    configure_navigation(path, "gestural")
    arguments = [
        "capture",
        "home",
        "--config",
        str(path),
        "--locale",
        "en",
        "--theme",
        "light",
        "--dry-run",
    ]

    result = runner.invoke(app, arguments)
    invalid = runner.invoke(app, [*arguments, "--navigation", "three-button"])

    assert result.exit_code == 0
    assert "Navigation\n" not in result.output
    assert invalid.exit_code == 2
    assert "only applies to captures configured with navigation: all" in invalid.output


def test_capture_rejects_unknown_navigation_mode(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    configure_navigation(path, "all")
    result = runner.invoke(
        app,
        [
            "capture",
            "home",
            "--config",
            str(path),
            "--locale",
            "en",
            "--theme",
            "light",
            "--navigation",
            "two-button",
            "--non-interactive",
            "--dry-run",
        ],
    )
    assert result.exit_code == 2
    assert "Unknown navigation mode: two-button" in result.output


def test_doctor_reports_system_navigation_capabilities(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    path = write_config(tmp_path)
    configure_navigation(path, "all")
    (tmp_path / "gradlew").touch()
    device = Device("ABC", "device", "Pixel 8", "pixel", 35)
    monkeypatch.setattr("aasg.cli.shutil.which", lambda executable: f"/bin/{executable}")
    monkeypatch.setattr("aasg.cli.discover_devices", lambda adb: [device])
    monkeypatch.setattr("aasg.cli.enrich_device", lambda adb, found: found)
    monkeypatch.setattr("aasg.cli.active_user", lambda adb, serial: 0)
    monkeypatch.setattr(
        "aasg.cli.navigation_state",
        lambda adb, serial, user: NavigationState(("gestural", "three-button"), ("three-button",)),
    )

    result = runner.invoke(app, ["doctor", "--config", str(path)])

    assert result.exit_code == 0
    assert "System navigation" in result.output
    assert "active three-button" in result.output


def test_doctor_reports_missing_configured_ffmpeg_encoders(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["pipelines"] = {"copy": {"steps": []}}
    image = data["captures"]["home"]["artifacts"][0]
    image["renditions"] = [
        {"publish_dir": "screenshots/framed/{locale}", "pipeline": "copy", "extension": ".jpeg"}
    ]
    video_capture = copy.deepcopy(data["captures"]["home"])
    video_capture["artifacts"][0].update(
        {"id": "walkthrough", "type": "video", "publish_dir": "videos/raw/{locale}"}
    )
    video_capture["artifacts"][0]["renditions"] = [
        {"publish_dir": "videos/processed/{locale}", "pipeline": "copy", "extension": ".webm"}
    ]
    data["captures"]["walkthrough"] = video_capture
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    monkeypatch.setattr("aasg.cli.shutil.which", lambda executable: f"/bin/{executable}")
    monkeypatch.setattr("aasg.cli.discover_devices", lambda adb: [])
    commands: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=" V..... mjpeg  JPEG encoder\n")

    monkeypatch.setattr("aasg.preflight.subprocess.run", fake_run)

    result = runner.invoke(app, ["doctor", "--config", str(path), "--json"])
    encoder_check = next(
        check for check in json.loads(result.output) if check["check"] == "FFmpeg encoders"
    )

    assert result.exit_code == 3
    assert commands == [["/bin/ffmpeg", "-hide_banner", "-encoders"]]
    assert encoder_check == {
        "check": "FFmpeg encoders",
        "ok": False,
        "detail": "required: libvpx-vp9, mjpeg; missing: libvpx-vp9",
    }


def test_doctor_includes_intermediate_render_encoders(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["pipelines"] = {"resize": {"steps": [{"type": "resize", "width": 100, "height": 200}]}}
    artifact = data["captures"]["home"]["artifacts"][0]
    artifact["renditions"] = [
        {"publish_dir": "screenshots/framed/{locale}", "pipeline": "resize", "extension": ".jpeg"}
    ]
    path.write_text(yaml.safe_dump(data, sort_keys=False))

    assert required_render_encoders(load_config(path)) == {"png", "mjpeg"}

    artifact["type"] = "video"
    artifact["publish_dir"] = "videos/raw/{locale}"
    artifact["renditions"] = [
        {"publish_dir": "videos/processed/{locale}", "pipeline": "resize", "extension": ".webm"}
    ]
    path.write_text(yaml.safe_dump(data, sort_keys=False))

    assert required_render_encoders(load_config(path)) == {"ffv1", "libvpx-vp9"}


def test_capture_previews_previous_selection_before_confirmation(
    tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    path = write_config(tmp_path)
    monkeypatch.setattr(
        "aasg.cli.load_selection",
        lambda _: {
            "device": "emulator-5554",
            "captures": ["home"],
            "locales": ["en"],
            "themes": ["light"],
            "navigation": ["gestural", "three-button"],
        },
    )

    result = runner.invoke(
        app,
        ["capture", "--config", str(path), "--dry-run"],
        input="y\n",
    )

    assert result.exit_code == 0
    assert "Previous selection:" in result.output
    assert "Device:" not in result.output
    assert "Captures: Home (home)" in result.output
    assert "Locales: English (en)" in result.output
    assert "Themes: Light (light)" in result.output
    assert "Navigation for 'all' captures: Gesture navigation (gestural), " in result.output
    assert "Use the previous capture selection? [Y/n]:" in result.output


def test_capture_reused_selection_uses_only_current_online_device(
    tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    path = write_config(tmp_path)
    chosen: list[str] = []
    saved: list[dict[str, object]] = []
    monkeypatch.setattr(
        "aasg.cli.load_selection",
        lambda _: {
            "device": "stale-device",
            "captures": ["home"],
            "locales": ["en"],
            "themes": ["light"],
            "navigation": [],
        },
    )
    monkeypatch.setattr("aasg.cli.discover_devices", lambda adb: [Device("current", "device")])
    monkeypatch.setattr(
        "aasg.cli.enrich_device", lambda adb, device: Device(device.serial, "device", api=35)
    )

    def record_capture(self, **kwargs):  # type: ignore[no-untyped-def]
        chosen.append(kwargs["device"].serial)
        return CaptureOutcome(tmp_path, 1, 0, 0, {})

    monkeypatch.setattr("aasg.cli.CaptureRunner.run", record_capture)
    monkeypatch.setattr("aasg.cli.save_selection", lambda _, selection: saved.append(selection))

    result = runner.invoke(app, ["capture", "--config", str(path)], input="y\n")

    assert result.exit_code == 0
    assert chosen == ["current"]
    assert saved == [
        {"captures": ["home"], "locales": ["en"], "themes": ["light"], "navigation": []}
    ]


def test_capture_without_device_prompts_when_multiple_are_online(
    tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    path = write_config(tmp_path)
    chosen: list[str] = []
    devices = [
        Device("first", "device", model="Pixel 8"),
        Device("second", "device", model="Pixel 9"),
    ]
    monkeypatch.setattr("aasg.cli.discover_devices", lambda adb: devices)
    monkeypatch.setattr(
        "aasg.cli.enrich_device", lambda adb, device: Device(device.serial, "device", api=35)
    )
    monkeypatch.setattr("aasg.cli.load_selection", lambda _: None)
    monkeypatch.setattr("aasg.cli.save_selection", lambda *_: None)

    def record_capture(self, **kwargs):  # type: ignore[no-untyped-def]
        chosen.append(kwargs["device"].serial)
        return CaptureOutcome(tmp_path, 1, 0, 0, {})

    monkeypatch.setattr("aasg.cli.CaptureRunner.run", record_capture)
    args = ["capture", "home", "--config", str(path), "--locale", "en", "--theme", "light"]

    result = runner.invoke(app, args, input="2\n")
    non_interactive = runner.invoke(app, [*args, "--non-interactive"])

    assert result.exit_code == 0
    assert "Devices" in result.output
    assert "Pixel 8" in result.output
    assert "Pixel 9" in result.output
    assert "Choose a device" in result.output
    assert chosen == ["second"]
    assert non_interactive.exit_code != 0
    assert "More than one device is online; pass --device" in non_interactive.output
