---
title: How AASG works
description: What AASG is for, and the boundary it keeps with your Android app.
---

AASG runs the capture tests you own, collects their AndroidX Test Storage output, and
turns it into screenshots and video under stable file names.

```text
aasg.yaml → instrumentation test (once per variant) → validate → render → publish
```

## Use AASG when

- your tests can put the app into each state you want to show;
- you need the same capture across locales, themes, or navigation modes;
- raw captures need repeatable cropping, resizing, framing, redaction, or video processing;
- a store listing, website, or release needs predictably named files.

## What stays in your app

Your instrumentation tests handle navigation, fixtures, app state, UI synchronization,
locale and theme selection, and writing the media. AASG is not another UI automation
engine and does not replace Compose testing, UI Automator, Gradle, ADB, or FFmpeg.

The one exception is declared Android prerequisites, such as runtime permissions, which
AASG applies before each variant and restores afterwards.

## What AASG guarantees

- **One variant per test run.** Each invocation gets exactly one locale and theme.
- **Fresh output only.** Missing or stale files fail the capture.
- **Safe publishing.** A stable file is replaced only after its whole variant succeeds.
- **Traceable results.** Versioned manifests and redacted logs record how each file was made.

Continue with the [Quickstart](../getting-started/quickstart/).
