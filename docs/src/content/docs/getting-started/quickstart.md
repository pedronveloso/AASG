---
title: Quickstart
description: Install AASG, connect it to an Android capture test, and run the first capture.
---

## Prerequisites

Use macOS for the supported host experience. Install Python 3.12 or newer, Android
SDK Platform Tools (including ADB), FFmpeg and FFprobe, and an Android project using
AGP 8+ with AndroidX Test Storage. The project also needs a Gradle wrapper.

Install the released command-line tool:

```shell
uv tool install android-automated-screengrabs
# Or: pipx install android-automated-screengrabs
aasg --version
```

Released versions are published on [PyPI](https://pypi.org/project/android-automated-screengrabs/). For a checkout under development, use `uv sync` and run `uv run aasg --help`.

## 1. Write a capture test

The examples use a made-up notes app, `com.example.notes`. Add the testkit to your app
module, using the same version as `aasg --version`:

```kotlin
androidTestImplementation("io.github.pedronveloso:aasg-testkit:<version>")
```

Then put the app into the state you want and save a screenshot to AndroidX Test Storage.
This example uses Jetpack Compose and its UI test library. In a View-based app, launch and
wait for the screen with your usual test tools; saving the screenshot is the same.

```kotlin
package com.example.notes

import android.graphics.Bitmap
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.platform.io.PlatformTestStorageRegistry
import com.pedronveloso.aasg.testkit.CaptureOutputPaths
import org.junit.Rule
import org.junit.Test

class HomeCaptureTest {
  @get:Rule val composeRule = createAndroidComposeRule<MainActivity>()

  @Test
  fun captureHome() {
    val arguments = InstrumentationRegistry.getArguments()
    val locale = arguments.getString("screenshotLocale", "en")
    val theme = arguments.getString("screenshotTheme", "light")

    // Apply the locale and theme, and load demo data, the way your tests already do.
    composeRule.waitForIdle()

    val screenshot = InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()
    PlatformTestStorageRegistry.getInstance()
      .openOutputFile(CaptureOutputPaths.image("home", locale, theme))
      .use { screenshot.compress(Bitmap.CompressFormat.PNG, 100, it) }
  }
}
```

The argument names match `locale_argument` and `theme_argument` in the configuration.
For `en` and `light` the helper writes `aasg/screenshots/en/home-light.png`, which is
where AASG looks for the capture `home`.

## 2. Create `aasg.yaml`

From the Android project root, run `aasg init` and edit the generated file. A small
working configuration looks like this:

```yaml
schema: 10

android:
  test_task: ":app:connectedDebugAndroidTest"
  additional_output_dir: app/build/outputs/connected_android_test_additional_output
  locale_argument: screenshotLocale
  theme_argument: screenshotTheme

variants:
  locales: {en: English, es: Spanish}
  themes: {light: Light, dark: Dark}

captures:
  home:
    label: Note list
    test: com.example.notes.HomeCaptureTest
    artifacts:
      - id: home
        type: image
        publish_dir: screenshots/raw/{locale}
```

See the [schema reference](../../reference/configuration/) for video, renditions, and
device frames.

## 3. Validate before running hardware

```shell
aasg config validate
aasg doctor
```

`config validate` catches unknown fields, unsafe paths, missing references, and invalid
recipe combinations. `doctor` checks host tools, devices, and required frame assets.

## 4. Capture one journey

```shell
aasg capture home
```

For CI or repeatable automation, make the selection explicit:

```shell
aasg capture home --device emulator-5554 --locale en --theme light --non-interactive
```

Add `--navigation gestural` or `--navigation three-button` only when the selected
capture uses `navigation: all`. AASG includes the navigation mode in each generated
filename, so variants publish separately.

Add `--dry-run` to list the files a run would publish, without touching Android tooling:

```shell
aasg capture home --locale all --theme all --dry-run --non-interactive
```

```text
Planned assets:
  artifacts/screenshots/raw/en/home-light.png
  artifacts/screenshots/raw/en/home-dark.png
  artifacts/screenshots/raw/es/home-light.png
  artifacts/screenshots/raw/es/home-dark.png
```

A real run creates a run manifest and command logs under the configured
run-log root, then prints the generated artifact paths.

Next, learn how [the Android test contract](../../concepts/android-test-contract/) and
the [capture workflow](../../guides/capture-workflow/) fit together.
