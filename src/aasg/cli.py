"""AASG command-line interface."""

from __future__ import annotations

import json
import shutil
import signal
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, nullcontext, redirect_stdout
from pathlib import Path
from types import FrameType
from typing import Annotated, Any, NoReturn

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table
from rich.text import Text

from aasg import __version__
from aasg.android import (
    NAVIGATION_MODES,
    Device,
    active_user,
    discover_devices,
    enrich_device,
    navigation_state,
    redact_error,
    require_active_navigation,
)
from aasg.capture import (
    CaptureOutcome,
    CaptureRunner,
    Selection,
    configured_variants,
    expand_capture_ids,
    expand_navigation_modes,
    expand_variant_ids,
    has_selectable_navigation,
    published_asset_paths,
    renderable_variants,
    selection_for,
)
from aasg.config import STARTER_CONFIG, load_config, project_path, resolve_inside
from aasg.errors import (
    AasgError,
    CaptureError,
    ConfigurationError,
    ExitCode,
    PrerequisiteError,
)
from aasg.export import export_hyperframes
from aasg.frames import (
    cache_root,
    frame_cache_available,
    list_frames,
    refresh_source,
    resolve_frame,
)
from aasg.index import index_path
from aasg.media import MediaProcessor
from aasg.models import (
    AasgConfig,
    CaptureConfig,
    DeviceFrameStep,
    NavigationMode,
    RemoteFrameSource,
)
from aasg.preflight import (
    ffmpeg_encoder_check,
    require_media_prerequisites,
    webp_tool_check,
)
from aasg.runs import VariantKey, latest_capture_run, load_run, unfinished_variants
from aasg.schema import generate_schema
from aasg.state import load_selection, save_selection

app = typer.Typer(
    help="Deterministic Android capture-to-publish pipelines.",
    no_args_is_help=True,
    invoke_without_command=True,
)
config_app = typer.Typer(help="Validate and inspect project configuration.")
frames_app = typer.Typer(help="Inspect and cache device-frame assets.")
app.add_typer(config_app, name="config")
app.add_typer(frames_app, name="frames")
export_app = typer.Typer(help="Copy published assets into video tool projects.")
app.add_typer(export_app, name="export")
console = Console(stderr=True)
NAVIGATION_CHOICES = {
    "gestural": "Gesture navigation",
    "three-button": "Three-button navigation",
}

ConfigOption = Annotated[
    Path, typer.Option("--config", "-c", help="Path to aasg.yaml.", dir_okay=False)
]


def _previous_selection_summary(previous: dict[str, object], config: AasgConfig) -> str:
    def values(key: str) -> list[str]:
        value = previous.get(key)
        return [str(item) for item in value] if isinstance(value, list) else []

    def labeled(ids: list[str], labels: Mapping[str, str]) -> str:
        return (
            ", ".join(f"{labels[item]} ({item})" if item in labels else item for item in ids)
            or "none"
        )

    capture_labels = {capture_id: capture.label for capture_id, capture in config.captures.items()}
    return (
        "Previous selection:\n"
        f"  Captures: {labeled(values('captures'), capture_labels)}\n"
        f"  Locales: {labeled(values('locales'), config.variants.locales)}\n"
        f"  Themes: {labeled(values('themes'), config.variants.themes)}\n"
        f"  Navigation for 'all' captures: "
        f"{labeled(values('navigation'), NAVIGATION_CHOICES)}"
    )


JsonOption = Annotated[
    bool, typer.Option("--json", help="Print one JSON object on standard output.")
]


def _emit(payload: object) -> None:
    typer.echo(json.dumps(payload))


@contextmanager
def _stdout_reserved(json_output: bool) -> Iterator[None]:
    """Send prompts and tool output to stderr so stdout carries only JSON."""
    with redirect_stdout(sys.stderr) if json_output else nullcontext():
        yield


def _fail_interrupted(error: BaseException, json_output: bool) -> NoReturn:
    console.print("[yellow]Interrupted[/yellow]")
    code = int(ExitCode.INTERRUPTED)
    if json_output:
        _emit({"error": {"type": "Interrupted", "message": "Interrupted", "exit_code": code}})
    raise typer.Exit(code) from error


def _fail(error: Exception, json_output: bool = False) -> NoReturn:
    if isinstance(error, typer.Abort):
        error = ConfigurationError(
            "A prompt was closed without an answer; pass capture IDs or --all "
            "with --non-interactive"
        )
    if isinstance(error, AasgError):
        code = int(error.exit_code)
    elif isinstance(error, ValidationError):
        code = int(ExitCode.USAGE)
    else:
        code = int(ExitCode.PROCESSING_FAILED)
    if json_output:
        _emit(
            {
                "error": {
                    "type": type(error).__name__,
                    "message": redact_error(error),
                    "exit_code": code,
                }
            }
        )
    console.print(f"[red]Error:[/red] {error}")
    raise typer.Exit(code) from error


@app.callback()
def root(
    version: Annotated[bool, typer.Option("--version", help="Show the AASG version.")] = False,
) -> None:
    if version:
        typer.echo(__version__)
        raise typer.Exit()


@app.command("init")
def initialize(
    destination: Annotated[
        Path, typer.Argument(help="Configuration file to create.", dir_okay=False)
    ] = Path("aasg.yaml"),
    json_output: JsonOption = False,
) -> None:
    """Create a commented starter configuration."""
    if destination.exists():
        _fail(
            ConfigurationError(f"Refusing to overwrite existing file: {destination}"), json_output
        )
    try:
        destination.write_text(STARTER_CONFIG, encoding="utf-8")
    except OSError as error:
        _fail(error, json_output)
    if json_output:
        _emit({"created": str(destination)})
        return
    console.print(f"Created [bold]{destination}[/bold]")


@config_app.command("validate")
def validate_config(
    config_path: ConfigOption = Path("aasg.yaml"), json_output: JsonOption = False
) -> None:
    """Strictly validate a project configuration."""
    try:
        config = load_config(config_path)
    except Exception as error:
        _fail(error, json_output)
    if json_output:
        _emit(
            {
                "valid": True,
                "schema": config.schema_version,
                "captures": len(config.captures),
                "pipelines": len(config.pipelines),
            }
        )
        return
    console.print(
        f"Valid schema {config.schema_version}: {len(config.captures)} capture(s), "
        f"{len(config.pipelines)} pipeline(s)"
    )


@app.command("schema")
def print_schema() -> None:
    """Print the JSON Schema of aasg.yaml, with field descriptions."""
    typer.echo(json.dumps(generate_schema(), indent=2))


@app.command("list")
def list_configured(
    config_path: ConfigOption = Path("aasg.yaml"), json_output: JsonOption = False
) -> None:
    """List the configured captures, groups, locales, themes, and pipelines."""
    try:
        config = load_config(config_path)
        artifact_root = project_path(config_path, config.project.artifact_root)
    except Exception as error:
        _fail(error, json_output)
    captures: list[dict[str, Any]] = [
        {
            "id": capture_id,
            "label": capture.label,
            "description": capture.description,
            "test": capture.test,
            "navigation": capture.navigation,
            "locales": [*(capture.locales or config.variants.locales)],
            "themes": [*(capture.themes or config.variants.themes)],
            "artifacts": [
                {
                    "id": artifact.id,
                    "type": artifact.type,
                    "metadata": artifact.metadata,
                    "pipelines": [rendition.pipeline for rendition in artifact.renditions],
                }
                for artifact in capture.artifacts
            ],
        }
        for capture_id, capture in config.captures.items()
    ]
    if json_output:
        _emit(
            {
                "captures": captures,
                "groups": config.variants.groups,
                "locales": config.variants.locales,
                "themes": config.variants.themes,
                "pipelines": list(config.pipelines),
                "index": str(index_path(artifact_root)),
            }
        )
        return
    table = Table("Capture", "Label", "Artifacts", "Locales", "Themes", "Navigation")
    for item in captures:
        table.add_row(
            item["id"],
            Text(item["label"]),
            ", ".join(f"{artifact['id']} ({artifact['type']})" for artifact in item["artifacts"]),
            ", ".join(item["locales"]),
            ", ".join(item["themes"]),
            item["navigation"],
        )
    output = Console()
    output.print(table)
    for name, members in config.variants.groups.items():
        output.print(f"Group {name}: {', '.join(members)}", markup=False)


@app.command()
def doctor(
    config_path: ConfigOption = Path("aasg.yaml"),
    json_output: Annotated[bool, typer.Option("--json", help="Print JSON results.")] = False,
) -> None:
    """Check host tools, project paths, configuration, and Android devices."""
    checks: list[dict[str, object]] = [
        {
            "check": "Python",
            "ok": sys.version_info >= (3, 12),
            "detail": sys.version.split()[0],
        }
    ]
    try:
        config = load_config(config_path)
        checks.append({"check": "configuration", "ok": True, "detail": str(config_path)})
        ffmpeg_path = shutil.which("ffmpeg")
        for name, executable in (
            ("adb", config.android.adb),
            ("ffmpeg", "ffmpeg"),
            ("ffprobe", "ffprobe"),
        ):
            path = shutil.which(executable)
            checks.append({"check": name, "ok": path is not None, "detail": path or "missing"})
        checks.append(ffmpeg_encoder_check(config, ffmpeg_path))
        checks.append(webp_tool_check(config))
        gradle = project_path(config_path, config.android.gradle_wrapper)
        checks.append({"check": "Gradle wrapper", "ok": gradle.is_file(), "detail": str(gradle)})
        if config.android.direct_instrumentation:
            direct = config.android.direct_instrumentation
            apk_paths = [
                project_path(config_path, direct.app_apk),
                project_path(config_path, direct.test_apk),
            ]
            checks.append(
                {
                    "check": "Instrumentation APKs",
                    "ok": True,
                    "detail": [
                        f"{path} ({'ready' if path.is_file() else 'built during preparation'})"
                        for path in apk_paths
                    ],
                }
            )
        output = project_path(config_path, config.android.additional_output_dir)
        checks.append(
            {
                "check": "Test Storage output",
                "ok": project_path(config_path, ".").is_dir(),
                "detail": f"configured at {output}",
            }
        )
        try:
            devices = discover_devices(config.android.adb)
            online = [
                enrich_device(config.android.adb, device)
                for device in devices
                if device.state == "device"
            ]
            checks.append(
                {
                    "check": "Android devices",
                    "ok": bool(online),
                    "detail": [f"{device.label}: {device.state}" for device in devices],
                }
            )
            checks.append(
                {
                    "check": "Device authorization",
                    "ok": bool(devices) and all(device.state == "device" for device in devices),
                    "detail": [
                        f"{device.label}: {device.state}"
                        for device in devices
                        if device.state != "device"
                    ]
                    or "all connected devices authorized",
                }
            )
            checks.append(
                {
                    "check": "Minimum API",
                    "ok": bool(online)
                    and all((device.api or 0) >= config.android.min_api for device in online),
                    "detail": f"requires API {config.android.min_api}+",
                }
            )
            required_navigation: set[NavigationMode] = set()
            for capture_config in config.captures.values():
                if capture_config.navigation == "all":
                    required_navigation.update(NAVIGATION_MODES)
                elif capture_config.navigation == "gestural":
                    required_navigation.add("gestural")
                elif capture_config.navigation == "three-button":
                    required_navigation.add("three-button")
            navigation_details: list[str] = []
            navigation_ok = True
            if required_navigation:
                for online_device in online:
                    try:
                        user = active_user(config.android.adb, online_device.serial)
                        state = navigation_state(config.android.adb, online_device.serial, user)
                        active = require_active_navigation(state)
                        missing = required_navigation - set(state.available)
                        navigation_ok = navigation_ok and not missing
                        detail = (
                            f"{online_device.label}: active {active}; available "
                            f"{', '.join(state.available) or 'none'}"
                        )
                        if missing:
                            detail += f"; missing {', '.join(sorted(missing))}"
                        navigation_details.append(detail)
                    except AasgError as error:
                        navigation_ok = False
                        navigation_details.append(f"{online_device.label}: {error}")
            checks.append(
                {
                    "check": "System navigation",
                    "ok": not required_navigation or (bool(online) and navigation_ok),
                    "detail": navigation_details
                    if required_navigation
                    else "all captures ignore system navigation",
                }
            )
        except AasgError as error:
            checks.append({"check": "Android devices", "ok": False, "detail": str(error)})
        frame_requirements = {
            (step.source, step.frame)
            for pipeline in config.pipelines.values()
            for step in pipeline.steps
            if isinstance(step, DeviceFrameStep)
        }
        frame_statuses = [
            (source, frame, *frame_cache_available(config, config_path, source, frame))
            for source, frame in sorted(frame_requirements)
        ]
        checks.append(
            {
                "check": "Frame cache",
                "ok": all(status[2] for status in frame_statuses),
                "detail": [
                    f"{source}/{frame}: {'ready' if ready else detail}"
                    for source, frame, ready, detail in frame_statuses
                ]
                or f"no frames required ({cache_root()})",
            }
        )
    except Exception as error:
        checks.append({"check": "configuration", "ok": False, "detail": str(error)})

    if json_output:
        typer.echo(json.dumps(checks, indent=2))
    else:
        table = Table("Check", "Status", "Detail")
        for check in checks:
            table.add_row(
                str(check["check"]),
                "OK" if check["ok"] else "FAIL",
                str(check["detail"]),
            )
        console.print(table)
    if not all(bool(check["ok"]) for check in checks):
        raise typer.Exit(int(ExitCode.UNAVAILABLE))


@app.command()
def capture(
    capture_ids: Annotated[
        list[str] | None, typer.Argument(help="Capture IDs or group names.")
    ] = None,
    config_path: ConfigOption = Path("aasg.yaml"),
    device_serial: Annotated[str | None, typer.Option("--device")] = None,
    locales: Annotated[list[str] | None, typer.Option("--locale")] = None,
    themes: Annotated[list[str] | None, typer.Option("--theme")] = None,
    navigation_modes: Annotated[
        list[str] | None,
        typer.Option(
            "--navigation",
            help="Navigation mode for captures configured with navigation: all.",
        ),
    ] = None,
    all_captures: Annotated[bool, typer.Option("--all")] = False,
    failed_only: Annotated[
        bool,
        typer.Option(
            "--failed", help="Rerun the variants that did not succeed in the last capture run."
        ),
    ] = False,
    non_interactive: Annotated[bool, typer.Option("--non-interactive")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    verbose: Annotated[bool, typer.Option("--verbose")] = False,
    json_output: JsonOption = False,
) -> None:
    """Run configured capture variants and publish their artifacts."""
    try:
        config = load_config(config_path)
        if failed_only:
            if capture_ids or all_captures or locales or themes or navigation_modes:
                raise ConfigurationError(
                    "--failed repeats the last run; do not pass captures or variant options"
                )
            previous_run, selection = _failed_selection(config, config_path)
            if selection is None:
                console.print(f"Nothing to rerun: every variant in {previous_run.name} succeeded")
                if json_output:
                    _emit(
                        _summary(
                            config,
                            config_path,
                            CaptureOutcome(previous_run, 0, 0, 0, {}),
                        )
                    )
                return
        else:
            with _stdout_reserved(json_output):
                selection = _resolve_selection(
                    config,
                    config_path,
                    capture_ids=capture_ids,
                    locales=locales,
                    themes=themes,
                    navigation_modes=navigation_modes,
                    all_captures=all_captures,
                    non_interactive=non_interactive,
                )

        if dry_run:
            device = Device(device_serial or "dry-run", "device")
        else:
            discovered = discover_devices(config.android.adb)
            with _stdout_reserved(json_output):
                device = _choose_device(discovered, device_serial, non_interactive)
            device = enrich_device(config.android.adb, device)
            if (device.api or 0) < config.android.min_api:
                raise PrerequisiteError(
                    f"{device.label} does not meet API {config.android.min_api}+"
                )
        if not dry_run and not failed_only:
            # Saved before running so a failed or interrupted run can be repeated.
            save_selection(
                config_path,
                {
                    "captures": selection.captures,
                    "locales": selection.locales,
                    "themes": selection.themes,
                    "navigation": selection.navigation_modes,
                },
            )
        if not dry_run:
            require_media_prerequisites(config, config_path, selection.captures)
        with _sigterm_as_interrupt(), _stdout_reserved(json_output):
            outcome = CaptureRunner().run(
                config=config,
                config_path=config_path,
                device=device,
                selection=selection,
                dry_run=dry_run,
                verbose=verbose,
                progress=_progress,
            )
        _report_outcome(config, config_path, outcome, dry_run=dry_run, json_output=json_output)
        restoration = outcome.manifest.get("navigation", {}).get("restoration", {})
        if isinstance(restoration, dict) and restoration.get("status") == "failed":
            console.print(
                "[red]Device navigation restoration failed.[/red] "
                f"{restoration.get('manual_command', '')}"
            )
        show_taps_restoration = outcome.manifest.get("show_taps", {}).get("restoration", {})
        if (
            isinstance(show_taps_restoration, dict)
            and show_taps_restoration.get("status") == "failed"
        ):
            console.print(
                "[red]Android Show taps restoration failed.[/red] "
                f"{show_taps_restoration.get('manual_command', '')}"
            )
        if outcome.exit_code:
            raise typer.Exit(outcome.exit_code)
    except typer.Exit:
        raise
    except KeyboardInterrupt as error:
        _fail_interrupted(error, json_output)
    except Exception as error:
        _fail(error, json_output)


@app.command("render")
def render_run(
    run_id: Annotated[
        str | None,
        typer.Argument(help="Run to render. Defaults to the last capture run."),
    ] = None,
    config_path: ConfigOption = Path("aasg.yaml"),
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    json_output: JsonOption = False,
) -> None:
    """Re-render and republish a previous run's captures without a device."""
    try:
        config = load_config(config_path)
        run_log_root = project_path(config_path, config.project.run_log_root)
        if run_id is None:
            source_run, manifest = latest_capture_run(run_log_root)
        else:
            source_run = resolve_inside(run_log_root, run_id)
            manifest = load_run(source_run)
        if not dry_run:
            captures = dict.fromkeys(
                key.capture for key in renderable_variants(source_run, manifest)
            )
            require_media_prerequisites(
                config, config_path, [item for item in captures if item in config.captures]
            )
        with _sigterm_as_interrupt(), _stdout_reserved(json_output):
            outcome = CaptureRunner().render(
                config=config,
                config_path=config_path,
                source_run=source_run,
                source_manifest=manifest,
                dry_run=dry_run,
                progress=_progress,
            )
        _report_outcome(config, config_path, outcome, dry_run=dry_run, json_output=json_output)
        if outcome.exit_code:
            raise typer.Exit(outcome.exit_code)
    except typer.Exit:
        raise
    except KeyboardInterrupt as error:
        _fail_interrupted(error, json_output)
    except Exception as error:
        _fail(error, json_output)


def _resolve_selection(
    config: AasgConfig,
    config_path: Path,
    *,
    capture_ids: list[str] | None,
    locales: list[str] | None,
    themes: list[str] | None,
    navigation_modes: list[str] | None,
    all_captures: bool,
    non_interactive: bool,
) -> Selection:
    requested_captures = list(capture_ids or [])
    requested_locales = list(locales or [])
    requested_themes = list(themes or [])
    requested_navigation = list(navigation_modes or [])
    navigation_was_explicit = bool(requested_navigation)
    previous = load_selection(config_path)
    can_reuse_previous = (
        not requested_captures
        and not all_captures
        and not requested_locales
        and not requested_themes
        and not requested_navigation
        and previous
        and not non_interactive
    )
    reuse_previous = False
    if can_reuse_previous:
        assert previous is not None
        console.print(_previous_selection_summary(previous, config), style="dim", markup=False)
        reuse_previous = typer.confirm("Use the previous capture selection?", default=True)
    if reuse_previous:
        assert previous is not None
        requested_captures = list(previous.get("captures", []))
        requested_locales = list(previous.get("locales", []))
        requested_themes = list(previous.get("themes", []))
        requested_navigation = list(previous.get("navigation", []))

    if not requested_captures and not all_captures:
        if non_interactive:
            raise CaptureError("Choose captures or pass --all in non-interactive mode")
        requested_captures = _prompt_many(
            "Captures", config.captures, allow_groups=True, config=config
        )
    selected_captures = expand_capture_ids(config, requested_captures, all_captures)
    if not requested_locales:
        requested_locales = (
            ["all"] if non_interactive else _prompt_many("Locales", config.variants.locales)
        )
    if not requested_themes:
        requested_themes = (
            ["all"] if non_interactive else _prompt_many("Themes", config.variants.themes)
        )
    selected_locales = expand_variant_ids(
        requested_locales, config.variants.locales, name="locales"
    )
    selected_themes = expand_variant_ids(requested_themes, config.variants.themes, name="themes")
    navigation_is_selectable = has_selectable_navigation(config, selected_captures)
    if navigation_is_selectable:
        if not requested_navigation:
            requested_navigation = (
                ["all"] if non_interactive else _prompt_many("Navigation", NAVIGATION_CHOICES)
            )
        selected_navigation = expand_navigation_modes(requested_navigation)
    else:
        if navigation_was_explicit:
            raise ConfigurationError(
                "--navigation only applies to captures configured with navigation: all"
            )
        selected_navigation = []
    return Selection(selected_captures, selected_locales, selected_themes, selected_navigation)


def _failed_selection(config: AasgConfig, config_path: Path) -> tuple[Path, Selection | None]:
    run_root, manifest = latest_capture_run(project_path(config_path, config.project.run_log_root))
    variants = unfinished_variants(manifest)
    if not variants:
        return run_root, None
    configured = configured_variants(config)
    stale = [key.name for key in variants if key not in configured]
    if stale:
        raise ConfigurationError(
            f"Variants from the last run are no longer configured: {', '.join(stale)}"
        )
    return run_root, selection_for(variants)


@contextmanager
def _sigterm_as_interrupt() -> Iterator[None]:
    """Treat SIGTERM like Ctrl-C so processes stop and device settings are restored."""
    received = False

    def interrupt(signum: int, frame: FrameType | None) -> None:
        nonlocal received
        if not received:  # a repeated signal must not cut restoration short
            received = True
            raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, interrupt)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _progress(message: str) -> None:
    console.print(message, markup=False, highlight=False, soft_wrap=True)


def _summary(config: AasgConfig, config_path: Path, outcome: CaptureOutcome) -> dict[str, Any]:
    """Describe a run well enough that callers need not parse its manifest or logs."""
    run_root = outcome.run_root
    manifest = outcome.manifest
    project_root = config_path.resolve().parent
    variants: list[dict[str, Any]] = []
    for record in manifest.get("variants", []):
        item = {field: record.get(field) for field in VariantKey._fields}
        item["status"] = record.get("status")
        for field in ("error", "exit_code", "duration_seconds"):
            if field in record:
                item[field] = record[field]
        if "log" in record:
            item["log"] = str(run_root / record["log"])
        item["assets"] = published_asset_paths({"variants": [record]}, project_root)
        variants.append(item)
    index = index_path(project_path(config_path, config.project.artifact_root))
    summary: dict[str, Any] = {
        "run": str(run_root),
        "manifest": str(run_root / "run.json"),
        "index": str(index) if index.is_file() else None,
        "succeeded": outcome.succeeded,
        "failed": outcome.failed,
        "exit_code": outcome.exit_code,
        "assets": manifest.get("assets", []),
        "variants": variants,
    }
    # Failures before or after the variants themselves are reported at the top level.
    if "prepare_error" in manifest:
        summary["error"] = {
            "message": manifest["prepare_error"],
            "exit_code": outcome.exit_code,
            "log": str(run_root / "prepare.log"),
        }
    warnings: list[str] = []
    for name in ("navigation", "show_taps", "defaults"):
        section = manifest.get(name) or {}
        if section.get("status") == "failed" and "error" not in summary:
            summary["error"] = {"message": section.get("error"), "exit_code": outcome.exit_code}
        elif section.get("status") == "warning":
            warnings.append(f"{name}: {section.get('error', 'could not be applied')}")
        restoration = section.get("restoration") or {}
        if restoration.get("status") in {"failed", "warning"}:
            detail = restoration.get("manual_command") or restoration.get("error") or ""
            warnings.append(f"{name} restoration {restoration['status']}: {detail}".rstrip(": "))
    if warnings:
        summary["warnings"] = warnings
    return summary


def _report_outcome(
    config: AasgConfig,
    config_path: Path,
    outcome: CaptureOutcome,
    *,
    dry_run: bool,
    json_output: bool,
) -> None:
    if json_output:
        _emit(_summary(config, config_path, outcome))
        return
    console.print(
        f"Run complete: [green]{outcome.succeeded} succeeded[/green], "
        f"[red]{outcome.failed} failed[/red]\nManifest: {outcome.run_root / 'run.json'}"
    )
    failures = [
        variant
        for variant in outcome.manifest.get("variants", [])
        if variant.get("status") != "succeeded"
    ]
    if failures:
        console.print("Failed variants:")
        for variant in failures:
            key = VariantKey.from_record(variant)
            _progress(f"  {key.name}: {variant.get('error', 'unknown error')}")
    assets = outcome.manifest.get("assets", [])
    if assets:
        label = "Planned assets" if dry_run else "Generated assets"
        console.print(f"{label}:")
        for asset in assets:
            console.print(f"  {asset}", markup=False)


@app.command("process")
def process_media(
    pipeline_id: Annotated[str, typer.Argument(help="Configured pipeline ID.")],
    source: Annotated[Path, typer.Argument(exists=True, dir_okay=False)],
    output: Annotated[Path, typer.Option("--output", "-o", dir_okay=False)],
    config_path: ConfigOption = Path("aasg.yaml"),
    metadata: Annotated[Path | None, typer.Option("--metadata", dir_okay=False)] = None,
    theme: Annotated[str | None, typer.Option("--theme")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    json_output: JsonOption = False,
) -> None:
    """Apply a configured media pipeline to an existing file."""
    try:
        config = load_config(config_path)
        if pipeline_id not in config.pipelines:
            raise CaptureError(f"Unknown pipeline: {pipeline_id}")
        result = MediaProcessor().process(
            source,
            output,
            config.pipelines[pipeline_id],
            config=config,
            config_path=config_path,
            metadata_path=metadata,
            variables={"theme": theme} if theme else None,
            dry_run=dry_run,
        )
        payload = {"output": str(output), "commands": result.commands, "frames": result.frames}
        if json_output:
            typer.echo(json.dumps(payload, indent=2))
        else:
            for command in result.commands:
                if dry_run:
                    console.print(command, markup=False)
                else:
                    console.print(command, style="dim", markup=False)
            if not dry_run:
                console.print(f"Wrote [bold]{output}[/bold]")
    except Exception as error:
        _fail(error, json_output)


@export_app.command("hyperframes")
def export_to_hyperframes(
    destination: Annotated[
        Path, typer.Argument(help="HyperFrames project directory.", file_okay=False)
    ],
    config_path: ConfigOption = Path("aasg.yaml"),
    capture_ids: Annotated[
        list[str] | None, typer.Option("--capture", help="Capture ID or group.")
    ] = None,
    locales: Annotated[list[str] | None, typer.Option("--locale")] = None,
    themes: Annotated[list[str] | None, typer.Option("--theme")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    json_output: JsonOption = False,
) -> None:
    """Copy published assets into a HyperFrames project with batch rows and variables."""
    try:
        config = load_config(config_path)
        if not destination.is_dir():
            raise ConfigurationError(f"HyperFrames project directory does not exist: {destination}")
        result = export_hyperframes(
            config,
            config_path,
            destination,
            captures=expand_capture_ids(config, capture_ids or [], not capture_ids),
            locales=expand_variant_ids(locales or [], config.variants.locales, name="locales"),
            themes=expand_variant_ids(themes or [], config.variants.themes, name="themes"),
            dry_run=dry_run,
        )
    except Exception as error:
        _fail(error, json_output)
    if json_output:
        _emit(
            {
                "destination": str(destination),
                "dry_run": dry_run,
                "files": result.files,
                "rows": len(result.rows),
                "warnings": result.warnings,
            }
        )
        return
    for warning in result.warnings:
        _progress(f"Warning: {warning}")
    for name in result.files:
        console.print(f"  {name}", markup=False)
    verb = "Would export" if dry_run else "Exported"
    console.print(f"{verb} {len(result.files)} file(s), {len(result.rows)} batch row(s)")


@frames_app.command("list")
def frames_list(
    source_name: Annotated[str, typer.Argument()],
    config_path: ConfigOption = Path("aasg.yaml"),
    json_output: JsonOption = False,
) -> None:
    """List frame IDs exposed by a remote source."""
    try:
        config = load_config(config_path)
        source = config.frame_sources.get(source_name)
        if not isinstance(source, RemoteFrameSource):
            raise CaptureError(f"Remote frame source not found: {source_name}")
        frame_ids = list_frames(source_name, source)
        if json_output:
            _emit({"source": source_name, "frames": list(frame_ids)})
            return
        for frame_id in frame_ids:
            typer.echo(frame_id)
    except Exception as error:
        _fail(error, json_output)


@frames_app.command("fetch")
def frames_fetch(
    source_name: Annotated[str, typer.Argument()],
    frame_id: Annotated[str, typer.Argument()],
    config_path: ConfigOption = Path("aasg.yaml"),
    json_output: JsonOption = False,
) -> None:
    """Fetch and cache one device frame."""
    try:
        config = load_config(config_path)
        asset = resolve_frame(config, config_path, source_name, frame_id)
        if json_output:
            _emit({"frame": asset.frame_id, "path": str(asset.frame_path.parent)})
            return
        console.print(f"Cached [bold]{asset.frame_id}[/bold] at {asset.frame_path.parent}")
    except Exception as error:
        _fail(error, json_output)


@frames_app.command("refresh")
def frames_refresh(
    source_name: Annotated[str | None, typer.Argument()] = None,
    config_path: ConfigOption = Path("aasg.yaml"),
    json_output: JsonOption = False,
) -> None:
    """Explicitly refresh one or all remote frame indexes."""
    try:
        config = load_config(config_path)
        refreshed: list[str] = []
        for name, source in config.frame_sources.items():
            if source_name and name != source_name:
                continue
            if isinstance(source, RemoteFrameSource):
                refresh_source(name, source)
                refreshed.append(name)
                console.print(f"Refreshed [bold]{name}[/bold]")
        if not refreshed:
            raise CaptureError("No matching remote frame source")
        if json_output:
            _emit({"refreshed": refreshed})
    except Exception as error:
        _fail(error, json_output)


def _prompt_many(
    title: str,
    choices: Mapping[str, object],
    *,
    allow_groups: bool = False,
    config: AasgConfig | None = None,
) -> list[str]:
    options = list(choices)
    if allow_groups and config is not None:
        options.extend(config.variants.groups)
    console.print(f"[bold]{title}[/bold]")
    for index, key in enumerate(options, start=1):
        choice = choices.get(key)
        label = (
            choice.label
            if isinstance(choice, CaptureConfig)
            else (choice if isinstance(choice, str) else key)
        )
        line = Text(f"  {index}) {key} — ")
        line.append(str(label), style="bold" if isinstance(choice, CaptureConfig) else "")
        console.print(line)
        if isinstance(choice, CaptureConfig) and choice.description:
            console.print(Text(f"     {choice.description}", style="dim"))
    response = typer.prompt("Choose comma-separated numbers or 'all'", default="all")
    if response.strip().lower() == "all":
        return list(choices)
    try:
        indexes = [int(value.strip()) - 1 for value in response.split(",")]
        selected = [options[index] for index in indexes if 0 <= index < len(options)]
    except (ValueError, IndexError) as error:
        raise CaptureError(f"Invalid {title.lower()} selection") from error
    if not selected or len(selected) != len(indexes):
        raise CaptureError(f"Invalid {title.lower()} selection")
    return selected


def _choose_device(devices: list[Device], requested: str | None, non_interactive: bool) -> Device:
    online = [device for device in devices if device.state == "device"]
    if requested:
        matching = [device for device in online if device.serial == requested]
        if not matching:
            raise PrerequisiteError(f"Device {requested!r} is not online and authorized")
        return matching[0]
    if len(online) == 1:
        return online[0]
    if not online:
        raise PrerequisiteError("No ADB-authorized devices or emulators are online")
    if non_interactive:
        raise PrerequisiteError("More than one device is online; pass --device")
    console.print("[bold]Devices[/bold]")
    for index, device in enumerate(online, start=1):
        console.print(f"  {index}) {device.label}")
    choice = int(typer.prompt("Choose a device", type=int))
    if choice < 1 or choice > len(online):
        raise PrerequisiteError("Invalid device selection")
    return online[choice - 1]


if __name__ == "__main__":
    app()
