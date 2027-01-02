---
title: Capture workflow
description: Expand a capture matrix, collect fresh media, and publish stable artifacts safely.
---

## Expand the configured matrix

Each selected capture can run across a declared set of locales, themes, and navigation
modes. AASG invokes instrumentation once per combination so app-owned tests see one
unambiguous requested state at a time.

Use `--all` to select every capture, `--locale all`, `--theme all`, and `--navigation
all` to expand variants. `--navigation` applies only to captures configured with
`navigation: all`.

```shell
aasg capture --all --locale all --theme all --navigation all \
  --device emulator-5554 --non-interactive
```

Two locales and two themes make four runs of a capture. With `navigation: all`, the two
navigation modes make it eight.

One capture of a chat screen, expanded over three locales and two themes:

<div class="examples">
<figure><img src="../../media/examples/chat-light.webp" alt="English chat, light theme" loading="lazy" /><figcaption><code>en</code>, light</figcaption></figure>
<figure><img src="../../media/examples/chat-es-light.webp" alt="Spanish chat, light theme" loading="lazy" /><figcaption><code>es-ES</code>, light</figcaption></figure>
<figure><img src="../../media/examples/chat-ja-light.webp" alt="Japanese chat, light theme" loading="lazy" /><figcaption><code>ja-JP</code>, light</figcaption></figure>
</div>

<div class="examples">
<figure><img src="../../media/examples/chat-dark.webp" alt="English chat, dark theme" loading="lazy" /><figcaption><code>en</code>, dark</figcaption></figure>
<figure><img src="../../media/examples/chat-es-dark.webp" alt="Spanish chat, dark theme" loading="lazy" /><figcaption><code>es-ES</code>, dark</figcaption></figure>
<figure><img src="../../media/examples/chat-ja-dark.webp" alt="Japanese chat, dark theme" loading="lazy" /><figcaption><code>ja-JP</code>, dark</figcaption></figure>
</div>

`navigation: all` adds the two Android navigation modes:

<div class="examples">
<figure><img src="../../media/examples/navigation-gestural.webp" alt="Chat screen with the gesture bar" loading="lazy" /><figcaption><code>gestural</code></figcaption></figure>
<figure><img src="../../media/examples/navigation-three-button.webp" alt="Chat screen with back, home, and recents buttons" loading="lazy" /><figcaption><code>three-button</code></figcaption></figure>
</div>

## Follow progress and rerun failures

`aasg capture` prints each variant as it starts and finishes, with the error and log
path for any that fail. Progress goes to standard error, so `--json` output stays
parseable.

After a flaky or interrupted run, repeat only what did not succeed:

```shell
aasg capture --failed
```

This reads the last real capture run under `project.run_log_root` and includes failed
variants and ones that never started. It takes no capture or variant options.

Before touching the device, AASG checks that FFprobe, the FFmpeg encoders, and the
device frames needed by the selected captures are available. A frame that is not cached
yet is downloaded at this point.

## Collect only fresh declared output

The normal execution path delegates to the configured Gradle test task and reads its
AndroidX Test Storage additional-output directory. A direct-instrumentation option is
available for Android/AGP user-selection incompatibilities: AASG still builds both
APKs with `prepare_tasks`, resolves the numeric Android user, then launches `am
instrument --user` and pulls the declared Test Storage directory.

## Preserve valid output on failure

A variant is collected and rendered in a run staging directory. AASG validates media,
semantic metadata, and output paths, hashes the artifact, then atomically updates the
stable path. Failed or interrupted variants leave any earlier valid stable output in
place.

Each real run writes a versioned manifest and redacted logs under `project.run_log_root`.
The manifest records the configuration, selection, device model/API, setting changes,
checksums, renderer commands, and frame provenance. Manifest schema 7 records the run
`kind` (`capture` or `render`), whether it was a `dry_run`, the `planned` variants, each
variant's `log`, and where metadata sidecars were published. Published files are listed
in the [asset index](../../reference/asset-index/). A
render also records its `source_run`.

Ctrl-C and `SIGTERM`, as sent by a cancelled CI job, both stop the running command,
restore managed device settings, and write the manifest. The variant that was in progress
is recorded as failed with the error `Interrupted`.

## Re-render without a device

Each run keeps the raw media and metadata it collected. After changing a pipeline, a
frame, or a redaction, render them again:

```shell
aasg render                                  # the last capture run
aasg render 20260101T120000Z-1a2b3c4d        # a specific run directory
```

Runs written before AASG 0.16.0 are not picked up by default, by `render` or
`capture --failed`. Pass their ID to `render` to use them.

`render` validates the staged media, applies the current configuration, and publishes
the raw and rendered files as a capture would. Variants with no staged media, such as
those whose test failed, are left alone. Rendering an older run replaces newer published
files with that run's media. Because `--failed` runs stage only what they reran, render
earlier runs by ID when you need their variants too.

## Use selection deliberately

Interactive runs remember the last capture, locale, theme, and navigation selections
outside the project, including those of failed and interrupted runs. Without `--device`,
AASG uses the sole online ADB-authorized device or emulator, or lists the online devices
for an interactive choice. With multiple online devices, automation must pass `--device`
alongside `--non-interactive`. Use `--dry-run` before a large matrix to inspect it
without calling Android tooling.
