# AASG

AASG is a deterministic, code-first Android capture-to-publish tool. It runs capture
journeys that already live in Android instrumentation tests, collects AndroidX Test
Storage output, and turns it into repeatable screenshots, cut-outs, and framed video.

AASG deliberately does not replace Compose testing, UI Automator, Gradle, ADB, or
FFmpeg. The app owns navigation and state; AASG owns the capture matrix, collection,
metadata, rendering recipes, and stable output.

## Documentation

The full guide covers first capture, the Android test contract, rendering, device-frame
licensing, the complete `aasg.yaml` schema, semantic metadata, and every CLI command:

- [AASG documentation](https://pedronveloso.github.io/AASG/)
- [Agent-readable Markdown index](https://pedronveloso.github.io/AASG/llms.txt)

The site is initially served from GitHub Pages. It will move to
`https://aasg.pedronveloso.com/` once the custom-domain DNS record is configured.

## Requirements

- Python 3.12 or newer
- An Android project using AGP 8+ and AndroidX Test Storage
- ADB from Android SDK Platform Tools
- A project Gradle wrapper
- FFmpeg and FFprobe
- libwebp's `cwebp` and `img2webp`, only for `.webp` renditions (`brew install webp`, or
  the `webp` package on Debian and Ubuntu)

## Use from agents and video tools

`aasg list --json` describes what a project can capture, `aasg schema` prints the
configuration schema, and `--json` gives machine-readable results and errors. Every
published asset is listed with its variant, dimensions, and duration in `aasg-index.json`
under the artifact root. Validated metadata sidecars are published beside their media, and
each source entry points to its sidecar. See the
[CLI reference](https://pedronveloso.github.io/AASG/reference/cli/) and the
[asset index](https://pedronveloso.github.io/AASG/reference/asset-index/).

`aasg export hyperframes <project>` copies published media into a
[HyperFrames](https://hyperframes.heygen.com/) project with batch rows and variables. See
[HyperFrames export](https://pedronveloso.github.io/AASG/guides/hyperframes/).

## Install and run

```shell
uv tool install android-automated-screengrabs
# or: pipx install android-automated-screengrabs
aasg init
aasg config validate
aasg doctor
aasg capture
```

Capture prints progress and failure reasons as it runs. `aasg capture --failed` reruns
only the variants that did not succeed, and `aasg render` applies your current pipelines
to the last run's captures without a device.

When `--device` is omitted, capture uses the only online ADB-authorized device or emulator.
If several are online, an interactive run lists them for selection; a non-interactive run
requires `--device` in that case. A previous capture selection never pins the device.

For source development, run `uv sync` and then `uv run aasg --help`.

Configuration schema 10 infers AndroidX Test Storage source paths from capture IDs, locale,
theme, and artifact type. Instrumentation tests can use `aasg-testkit` path builders to
write those files. Publication directories still use `publish_dir`; AASG generates
published filenames from capture IDs and selected variants. See the configuration
reference for migration from schema 9.

Released versions are published to
[PyPI](https://pypi.org/project/android-automated-screengrabs/). AASG still requires the Android
SDK Platform Tools, a Gradle wrapper, FFmpeg, and FFprobe; run `aasg doctor` after installation to
check the local prerequisites and encoders needed by configured renditions.

## Rendering

Pipelines can crop, resize, redact, frame, and fade captures, and draw gestures over
recordings. A rendition's `extension` picks the format, including `.webp` stills and `.gif`
or animated `.webp` clips. See the
[rendering guide](https://pedronveloso.github.io/AASG/guides/rendering/) for each operation
with examples.

## Android Studio plugin

The optional **AASG** plugin adds YAML completion, field documentation, structural
validation, and Cmd/Ctrl-click navigation to Java and Kotlin capture classes,
methods, and instrumentation runners in `aasg.yaml` and `aasg.yml`. Version 0.3.0
supports Android Studio from Quail 4 2026.1.4 Patch 1 (build 261.26222.65)
through platform branch 262, including Rabbit 2 2026.2.2. Keep Studio's bundled Java, Kotlin, YAML, and JSON support enabled.

For example, Cmd-click on macOS or Ctrl-click on Windows/Linux on the class name
in this capture entry opens its Kotlin or Java declaration:

```yaml
captures:
  home:
    label: Note list
    test: com.example.notes.HomeCaptureTest
```

Navigation also supports `Class#method`, comma-separated selectors, nested classes
using JVM `$` notation, and `android.direct_instrumentation.runner`. Class lookup
includes imported instrumentation-test roots and dependencies. Unresolved classes
and methods produce warnings after indexing finishes.

Build the installable ZIP with JDK 21 as the Gradle JVM, from the repository root:

```shell
./android-studio-plugin/gradlew -p android-studio-plugin buildPlugin
```

The ZIP is written to `android-studio-plugin/build/distributions/`. It is also
available as an artifact of the **Android Studio plugin** CI workflow. Install it
through **Settings → Plugins → gear menu → Install Plugin from Disk**. See
the [plugin build and installation guide](android-studio-plugin/README.md) and
[editor documentation](https://pedronveloso.github.io/AASG/guides/android-studio/).
Editor assistance uses a bundled schema and needs no Python installation. It
supports configuration schema 10; older schemas are flagged while class navigation
remains available. Use `aasg config validate` for complete semantic and filesystem
validation. The plugin is distributed as a ZIP and versioned independently from
the CLI and Android testkit.

## Development

Run the Python package checks from the repository root:

```shell
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest
uv build
npm ci
npm run commitlint -- --from HEAD~1 --to HEAD
```

Check the Android testkit with JDK 17 as the Gradle JVM:

```shell
./android-testkit/gradlew -p android-testkit \
  checkKotlinAbi test build generatePomFileForMavenPublication
```

Check the Android Studio plugin with JDK 21 as the Gradle JVM:

```shell
uv run python tools/generate_ide_schema.py --check
./android-studio-plugin/gradlew -p android-studio-plugin \
  checkKotlinFormat test buildPlugin verifyPluginProjectConfiguration verifyPlugin
```

The plugin build downloads pinned Studio `2026.1.4.8`. Add
`-PstudioLocalPath="/path/to/Android Studio.app"` to use an installed copy. The
[plugin guide](android-studio-plugin/README.md) also covers sandbox launches and
an optional navigation smoke test
against a real Android project.

When configuration models or editor field descriptions change, run
`uv run python tools/generate_ide_schema.py` and include the regenerated schema.
Maintain descriptions in `src/aasg/schema_descriptions.json`; CI checks
schema drift and documentation coverage. Python remains the source of truth for
the YAML contract and semantic validation.

Build the documentation with `npm ci --prefix docs` and `npm run build --prefix docs`.
See [AGENTS.md](AGENTS.md) for shared repository guidance and
[android-studio-plugin/AGENTS.md](android-studio-plugin/AGENTS.md) for plugin-specific rules.

### Selective CI validation

PRs and pushes to `main` run validation only for affected components. Python changes run
the Python checks on Ubuntu and macOS; Android testkit changes run its ABI, tests, and
packaging checks; IDE plugin changes run its schema, formatting, tests, packaging, and
compatibility checks; documentation changes run the documentation build. Commitlint
always runs. Plugin-only changes skip the full Python suite and Android testkit checks.

Configuration models, schema tooling/tests, and Python dependency configuration also
trigger plugin validation because its schema is generated from Python. The canonical
documentation YAML example also triggers Python validation. Root README and license
files trigger Python packaging validation; the root license also triggers plugin validation.
Changes to shared CI selection logic or either primary validation workflow run all checks.

The detector compares PRs against their merge base and pushes against the previous commit,
including deletions and both sides of renames. Unknown files or unavailable comparison
history run all checks. Repository guidance, review-agent configuration, and administrative
metadata are exempt; manual plugin runs always validate the plugin. Unrelated jobs appear
as skipped. The always-running **CI result** and **Plugin result** checks fail if detection
or any selected check fails, is cancelled, or unexpectedly skips; these are suitable required
checks for branch protection. Publishing, documentation deployment, and automated review
retain their existing triggers, and automated review skips pull requests opened by bot accounts
such as Dependabot. See the [contributor guide](https://pedronveloso.github.io/AASG/contributing/)
for the selection rules.

## License

AASG source code and documentation are licensed under the Apache License 2.0.
Third-party device-frame media retains its own license and provenance. See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
