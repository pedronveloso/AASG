---
title: CLI reference
description: Commands for configuring, capturing, processing, and managing frames.
---

Commands that load an existing configuration accept `--config` or `-c` for an
`aasg.yaml` path. `aasg init` instead takes an optional destination path. Run `aasg
--help` or `aasg <command> --help` to see Typer's current option descriptions.

## Common commands

```shell
aasg init                                   # write a starter aasg.yaml
aasg config validate                        # check the file
aasg doctor                                 # check tools and devices
aasg capture                                # choose captures interactively
aasg capture home --locale all --theme all  # every variant of one capture
aasg capture --all --dry-run --non-interactive
aasg capture --failed                       # only what failed last time
aasg render                                 # re-render the last run, no device
```

## `aasg init [PATH]`

Writes the starter configuration to `PATH`, defaulting to `aasg.yaml`. It refuses to
overwrite an existing file.

## `aasg config validate`

Loads and validates the strict YAML contract without connecting to Android. It prints the
schema version plus capture and pipeline counts.

## `aasg doctor`

Checks required host programs, connected devices, configuration paths, FFmpeg encoders and libwebp tools needed by
configured renditions, and the local cache status of frames referenced by configured pipelines.
Use `--json` for structured output.

## `aasg capture [CAPTURE_IDS...]`

Runs selected capture IDs or groups. Use `--all` to select every capture. Important options are:

| Option | Meaning |
| --- | --- |
| `--device` | Optional ADB device serial. Without it, use the sole online device or prompt when several are online. |
| `--locale` | Declared locale ID, or `all`. |
| `--theme` | Declared theme ID, or `all`. |
| `--navigation` | `gestural`, `three-button`, or `all`; only for captures with `navigation: all`. |
| `--non-interactive` | Reject prompts; with multiple online devices, require `--device`. |
| `--failed` | Rerun the variants that did not succeed in the last capture run. Takes no capture or variant options. |
| `--dry-run` | Resolve the matrix and commands without running tooling. |
| `--json` | Emit selected assets and run data as JSON. |

Without explicit arguments, an interactive run can reuse its previous capture and
variant selection, whether or not that run succeeded. The device is always resolved from
the current ADB list unless `--device` is supplied. That state is outside the project
directory.

Progress and failure details are written to standard error. Missing FFprobe, FFmpeg
encoders, libwebp tools, or device frames stop the command before anything is captured.

## `aasg render [RUN_ID]`

Re-renders the media staged by a previous run and publishes it again, without a device.
`RUN_ID` is a directory name under `project.run_log_root` and defaults to the last
capture run. Use `--dry-run` to list the planned files and `--json` for structured
output. See [the capture workflow](../../guides/capture-workflow/#re-render-without-a-device).

## `aasg process PIPELINE INPUT`

Applies a named pipeline to an existing file. Use `--output` for the target,
`--metadata` for semantic metadata, and `--theme` when a theme-keyed background requires
it. `--dry-run` prints the planned renderer commands.

The `--output` suffix must be `.png`, `.jpg`, `.jpeg`, or `.webp` for images, or `.mp4`, `.mov`,
`.mkv`, `.webm`, `.gif`, or `.webp` for videos. When encoding, PNG uses FFmpeg's `png` encoder, JPEG
uses `mjpeg`, GIF uses `gif`, WebM uses `libvpx-vp9`, and the other video containers use `libx264`.
WebP is written by libwebp: `cwebp` for images, and `img2webp` for videos, from frames that FFmpeg's
`png` encoder extracts. An ad hoc `aasg process --output` destination may need an encoder or tool that
`aasg doctor` did not check, because doctor checks the configured renditions. Pipelines with image
steps also need `png` for intermediate files; pipelines with video steps need `ffv1`.

## `aasg frames`

| Command | Behavior |
| --- | --- |
| `aasg frames list SOURCE` | Lists IDs exposed by one remote source. |
| `aasg frames fetch SOURCE FRAME_ID` | Resolves and verifies one frame. Remote sources download it into the cache; local sources read the declared local pack. |
| `aasg frames refresh [SOURCE]` | Refreshes one remote source, or every remote source when `SOURCE` is omitted. |

## `aasg list`

Prints the configured captures with their artifacts, locales, themes, and navigation
policy, plus groups and pipelines. It needs no device. `--json` also reports the path of
the [asset index](../asset-index/).

## `aasg schema`

Prints the JSON Schema of `aasg.yaml`, including field descriptions. It needs no project.

## `aasg export hyperframes DIRECTORY`

Copies published assets into an existing HyperFrames project and writes batch rows and
variable declarations. Options: `--capture` (ID or group), `--locale`, `--theme`,
`--dry-run`, and `--json`. See [HyperFrames export](../../guides/hyperframes/).

## JSON output

`config validate`, `doctor`, `init`, `list`, `capture`, `render`, `process`, `export`,
and the `frames` commands accept `--json`. Standard output then carries only JSON; progress,
prompts, and `--verbose` tool output go to standard error. Invalid command-line usage,
such as an unknown option, is still reported as text.

A command that cannot run prints:

```json
{"error": {"type": "ConfigurationError", "message": "…", "exit_code": 2}}
```

Two commands report failures in their normal output instead. `doctor` prints its list of
checks and exits `3` when any check fails. `capture` and `render` print a run summary once a
run has started, including when variants fail:

| Field | Meaning |
| --- | --- |
| `run`, `manifest` | Run directory and its `run.json`. |
| `index` | The asset index, or `null` if none has been written. |
| `succeeded`, `failed`, `exit_code` | Variant counts and the process exit code. |
| `assets` | Published media and JSON artifacts, relative to the directory of `aasg.yaml`. Metadata sidecars are listed in the index. |
| `variants` | `capture`, `navigation`, `locale`, `theme`, `status`, and `assets` for each. Failures add `error` and `exit_code`; captures add `log` and `duration_seconds` when available. |
| `error` | Present when preparation or device setup failed before the variants ran, with `message`, `exit_code`, and for preparation a `log`. |
| `warnings` | Present when device settings could not be applied or restored. |

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success. |
| `2` | Invalid usage or configuration. |
| `3` | A tool, device, or other prerequisite is unavailable. |
| `4` | Capture failed. |
| `5` | Media processing or another operation failed. |
| `130` | Interrupted. |
