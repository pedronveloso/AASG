---
title: Rendering pipelines
description: Apply typed, validated image and video operations to captured media.
---

A pipeline is a named, ordered list of operations. An artifact uses one through a
rendition, so the raw capture and each processed version are published side by side.
AASG validates the pipeline before doing any image or FFmpeg work.

## Prepare a store screenshot

This pipeline covers an email address, then resizes the image:

```yaml
captures:
  home:
    # label and test as usual
    artifacts:
      - id: home
        type: image
        metadata: true
        publish_dir: screenshots/raw/{locale}
        renditions:
          - publish_dir: screenshots/store/{locale}
            pipeline: store-listing

pipelines:
  store-listing:
    steps:
      - type: redact
        regions: [account-email]
        mode: solid
      - type: resize
        width: 1080
        height: 1920
```

`redact` covers named regions, so the test writes their position to a metadata file
beside the screenshot:

```kotlin
val media = CaptureOutputPaths.image("home", locale, theme)
PlatformTestStorageRegistry.getInstance()
  .openOutputFile(CaptureOutputPaths.metadata(media))
  .bufferedWriter()
  .use {
    it.write(
      """{"schema": 1, "media": "${media.substringAfterLast('/')}",
          "regions": {"account-email": {"x": 48, "y": 180, "width": 600, "height": 64}}}"""
    )
  }
```

## Render gestures on a video

```yaml
pipelines:
  social-video:
    frame_rate: 30
    crf: 18
    steps:
      - type: gesture_overlay
        color: "#FFFFFF"
        halo_color: "#000000A0"
        radius_px: 44
        trail: true
        motion: standard
```

## Available operations

| Operation | Purpose |
| --- | --- |
| `resize` | Resize with `contain`, `cover`, or `stretch` fit. |
| `crop` | Crop literal coordinates or a named semantic region. |
| `pad` | Place media on a colored canvas. |
| `background` | Apply one color or a theme-keyed color map. |
| `blur` | Blur a frame or image by sigma. |
| `redact` | Blur or cover named semantic regions. |
| `device_frame` | Place media into a verified frame asset. |
| `edge_fade` / `feather` | Fade selected edges or soften the alpha boundary. |
| `trim` / `temporal_fade` | Trim and fade video over time. |
| `gesture_overlay` | Render recorded taps, swipes, and drags over video. |

`gesture_overlay` may appear only once and must be the first step because its
coordinates refer to the untouched source video. It requires a video artifact with
metadata and `show_taps: false` on the capture.

## Process media outside a capture

Run a pipeline against an existing file with the same validation rules:

```shell
aasg process social-video raw.mp4 --metadata raw.metadata.json --output promo.mp4
```

Pass `--theme` only when a pipeline uses a theme-keyed background color. Detailed field
definitions are in the [schema reference](../reference/configuration/#pipelines).
