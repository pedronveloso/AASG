---
title: HyperFrames export
description: Copy published screenshots and recordings into a HyperFrames video project.
---

[HyperFrames](https://hyperframes.heygen.com/) renders video from HTML. Its projects keep
their media locally, so after a capture, copy what you published into the project:

```shell
aasg capture --all --non-interactive
aasg export hyperframes ../launch-video
```

The export reads the [asset index](../../reference/asset-index/) and writes:

| Path in the project | Contents |
| --- | --- |
| `assets/aasg/…` | Published media and metadata sidecars, in the same layout as the artifact root. |
| `aasg/rows.json` | One row for `render --batch` per locale, theme, and navigation mode. |
| `aasg/variables.json` | Declarations for every row key. |
| `aasg/media.json` | Size, duration, regions, and gestures for each asset. |

`--capture`, `--locale`, and `--theme` narrow the export, and `--dry-run` lists the files
without writing them. The export overwrites its own files and leaves everything else
alone, including files from earlier exports that the new one no longer lists. It stops if
a published file no longer matches the index. Files are written one at a time, so if a
write fails partway, for example on a full disk, run the export again.

## Swap media per variant

Each asset has a variable named after its capture, such as `walkthrough`. Captures with
several artifacts add the artifact ID, and renditions add the pipeline ID, as in
`home-pixel-8`. Declare the variables from `aasg/variables.json` on the composition and
bind them with `data-var-src`:

```html
<html data-composition-variables='[…contents of aasg/variables.json…]'>
  <video data-var-src="walkthrough" src="assets/aasg/videos/raw/en/walkthrough-light.mp4"
         muted playsinline data-start="0" data-track-index="0"></video>
</html>
```

```shell
npx hyperframes render --batch aasg/rows.json --strict-variables --output "renders/{name}.mp4"
```

A composition's total duration cannot be a variable. If recordings differ in length
between variants, size the composition for the longest one. If a row lacks an asset that
other rows have, the export warns, because that render would fall back to the default.

GIF and animated WebP renditions are left out, with a warning, because a `<video>` element
cannot play them. Export an MP4 or WebM instead.

JSON artifacts are copied and listed in `aasg/media.json`, but have no variable to bind.

## Gestures and regions

`aasg/media.json` gives positions as percentages of the frame and times in seconds, so
they apply at any scale. A tap has `x` and `y`, which map to the `targetX` and `targetY`
of the HyperFrames `touch-indicator` component:

```json
{"type": "tap", "at_seconds": 0.7, "cue_lead_seconds": 0.12, "x": 50.0, "y": 75.0}
```

Export the captured source when HyperFrames draws the gestures and device frame, and use
`show_taps: false` so the recording has no Android circles of its own. Renditions carry
no gestures, because resizing and framing move the coordinates.
