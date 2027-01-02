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
| `resize` | Resize to a width, a height, or both with `contain`, `cover`, or `stretch` fit. |
| `crop` | Crop literal coordinates or a named semantic region. |
| `pad` | Place media on a colored canvas. |
| `background` | Apply one color or a theme-keyed color map. |
| `blur` | Blur a frame or image by sigma. |
| `redact` | Blur or cover named semantic regions. |
| `device_frame` | Place media into a verified frame asset. |
| `edge_fade` / `feather` | Fade selected edges or soften the alpha boundary. |
| `hold` | Keep the last frame of a video on screen. |
| `trim` / `temporal_fade` | Trim and fade video over time. |
| `gesture_overlay` | Render recorded taps, swipes, and drags over video. |

`gesture_overlay` may appear only once and must be the first step because its
coordinates refer to the untouched source video. It requires a video artifact with
metadata and `show_taps: false` on the capture.

A recording ends as soon as the screen stops changing, which can be before the last cue
has finished. In that case the overlay holds the last frame until the cue finishes, for up
to five seconds. A cue that would need longer is reported as an error.

## What the operations look like

The examples below come from a small fixture app. Each YAML block is the pipeline that
produced the pictures next to it, taken from
[`docs/examples/aasg.yaml`](https://github.com/pedronveloso/AASG/blob/main/docs/examples/aasg.yaml).

### Resize

```yaml
pipelines:
  resize-contain:
    steps:
      - {type: resize, width: 1080, height: 1080, fit: contain}
  resize-cover:
    steps:
      - {type: resize, width: 1080, height: 1080, fit: cover}
  resize-stretch:
    steps:
      - {type: resize, width: 1080, height: 1080, fit: stretch}
```

<div class="examples">
<figure><img src="../../media/examples/resize-contain.webp" alt="Whole chat screen centered in a transparent square" loading="lazy" /><figcaption><code>contain</code> keeps everything and pads with transparency.</figcaption></figure>
<figure><img src="../../media/examples/resize-cover.webp" alt="Square cut from the middle of the chat screen" loading="lazy" /><figcaption><code>cover</code> fills the size and cuts off the rest.</figcaption></figure>
<figure><img src="../../media/examples/resize-stretch.webp" alt="Chat screen squashed into a square" loading="lazy" /><figcaption><code>stretch</code> ignores the aspect ratio.</figcaption></figure>
</div>

Give only `width` or only `height` to keep the aspect ratio:

```yaml
pipelines:
  half-width:
    steps:
      - {type: resize, width: 540}
```

<div class="examples">
<figure><img src="../../media/examples/half-width.webp" alt="Whole chat screen at half its width" loading="lazy" /><figcaption>A 1080 by 2400 capture comes out 540 by 1200, with nothing padded or cut.</figcaption></figure>
</div>

### Crop

A crop takes literal coordinates, or a named region from the metadata file with optional
`padding`. Padding stops at the edges of the media, while the region itself has to lie
inside it.

```yaml
pipelines:
  crop-literal:
    steps:
      - {type: crop, x: 0, y: 0, width: 1080, height: 1200}
  menu-crop:
    steps:
      - {type: crop, region: menu, padding: 64}
  menu-edge:
    steps:
      - {type: crop, region: menu, padding: 200}
```

<div class="examples">
<figure><img src="../../media/examples/crop-literal.webp" alt="Top of the chat screen" loading="lazy" /><figcaption>Literal coordinates: the top half.</figcaption></figure>
<figure><img src="../../media/examples/menu.webp" alt="Chat screen with an overflow menu open" loading="lazy" /><figcaption>The capture, with its menu open.</figcaption></figure>
<figure><img src="../../media/examples/menu-crop.webp" alt="Only the menu and a small margin around it" loading="lazy" /><figcaption>The <code>menu</code> region with padding.</figcaption></figure>
<figure><img src="../../media/examples/menu-edge.webp" alt="The menu with a wide margin that ends at the right edge of the screen" loading="lazy" /><figcaption>A larger <code>padding</code> stops at the right edge of the screen.</figcaption></figure>
</div>

### Highlight a menu or dialog

Follow a crop with `feather` to lift an overlay out of its screen, with edges that fade
into whatever page or slide it sits on. It works best when the screen behind the overlay
is not dimmed.

`feather` rounds its corners by default. Set `radius` to the corner radius of the overlay,
in pixels, so the fade follows its outline and no screen content is left beside its
corners. A Material dialog's 28 dp corners are 73 px on a 420 dpi screen. Without
`radius`, it equals `pixels`. Set `corners: square` for mitered corners.

```yaml
pipelines:
  menu-highlight:
    steps:
      - {type: crop, region: menu, padding: 64}
      - {type: feather, pixels: 64, radius: 11}
  dialog-crop:
    steps:
      - {type: crop, region: dialog, padding: 90}
  dialog-highlight:
    steps:
      - {type: crop, region: dialog, padding: 90}
      - {type: feather, pixels: 90, radius: 73}
  dialog-highlight-square:
    steps:
      - {type: crop, region: dialog, padding: 90}
      - {type: feather, pixels: 90, corners: square}
```

<div class="examples">
<figure><img src="../../media/examples/menu-highlight.webp" alt="Menu with soft edges" loading="lazy" /><figcaption>Menu, cropped and feathered.</figcaption></figure>
<figure><img src="../../media/examples/dialog.webp" alt="Chat screen with a mute notifications dialog" loading="lazy" /><figcaption>The capture, with a dialog open.</figcaption></figure>
<figure><img src="../../media/examples/dialog-crop.webp" alt="Dialog with a margin and hard edges" loading="lazy" /><figcaption>Dialog, cropped only.</figcaption></figure>
<figure><img src="../../media/examples/dialog-highlight.webp" alt="Dialog with soft edges" loading="lazy" /><figcaption>Dialog, cropped and feathered.</figcaption></figure>
<figure><img src="../../media/examples/dialog-highlight-square.webp" alt="Dialog with soft edges meeting in mitered corners" loading="lazy" /><figcaption>The same with <code>corners: square</code>.</figcaption></figure>
</div>

### Edge fade

`edge_fade` softens only the edges you name, which suits a screen that continues past
the picture.

```yaml
pipelines:
  edge-fade:
    steps:
      - {type: edge_fade, edges: [bottom], pixels: 900}
```

<div class="examples">
<figure><img src="../../media/examples/player.webp" alt="Music player screen" loading="lazy" /><figcaption>The capture.</figcaption></figure>
<figure><img src="../../media/examples/edge-fade.webp" alt="Music player fading out towards the bottom" loading="lazy" /><figcaption>Bottom edge faded to transparency.</figcaption></figure>
</div>

### Pad and background

`pad` centers the media on a larger canvas. Its default color is transparent, so a
following `background` can fill it, with one color or one per theme.

```yaml
pipelines:
  pad-color:
    steps:
      - {type: pad, width: 1240, height: 2560, color: "#3D5F90"}
  pad-background:
    steps:
      - {type: pad, width: 1240, height: 2560}
      - type: background
        color: {light: "#C9DAF8", dark: "#14213D"}
```

<div class="examples">
<figure><img src="../../media/examples/pad-color.webp" alt="Chat screen with a blue border" loading="lazy" /><figcaption><code>pad</code> with a color.</figcaption></figure>
<figure><img src="../../media/examples/pad-background-light.webp" alt="Light chat screen on a pale blue background" loading="lazy" /><figcaption>Theme-keyed background, light.</figcaption></figure>
<figure><img src="../../media/examples/pad-background-dark.webp" alt="Dark chat screen on a navy background" loading="lazy" /><figcaption>Theme-keyed background, dark.</figcaption></figure>
</div>

### Blur and redact

`blur` affects the whole frame. `redact` affects only the named regions, here the
contact name. The last step of each redaction pipeline crops to the top bar so the
result is easy to see.

```yaml
pipelines:
  blur:
    steps:
      - {type: blur, sigma: 12}
  redact-blur:
    steps:
      - {type: redact, regions: [contact-name]}
      - {type: crop, x: 0, y: 0, width: 1080, height: 420}
  redact-solid:
    steps:
      - {type: redact, regions: [contact-name], mode: solid, color: "#54656F"}
      - {type: crop, x: 0, y: 0, width: 1080, height: 420}
```

<div class="examples">
<figure><img src="../../media/examples/blur.webp" alt="Blurred chat screen" loading="lazy" /><figcaption><code>blur</code> over the whole screen.</figcaption></figure>
<figure><img src="../../media/examples/redact-before.webp" alt="Chat screen showing the contact name" loading="lazy" /><figcaption>The capture, before redaction.</figcaption></figure>
<figure><img src="../../media/examples/redact-blur.webp" alt="App bar with the contact name blurred" loading="lazy" /><figcaption><code>redact</code> with <code>mode: blur</code>.</figcaption></figure>
<figure><img src="../../media/examples/redact-solid.webp" alt="App bar with the contact name covered by a grey box" loading="lazy" /><figcaption><code>redact</code> with <code>mode: solid</code>.</figcaption></figure>
</div>

Blurred text can sometimes be guessed from its shape. Use `mode: solid` for anything that
must not be readable.

### Gesture overlay

```yaml
pipelines:
  gestures:
    steps:
      - {type: gesture_overlay, radius_px: 60}
      - {type: resize, width: 360, height: 800}
  gestures-reduced:
    steps:
      - {type: gesture_overlay, radius_px: 60, motion: reduced, trail: false}
      - {type: resize, width: 360, height: 800}
  gestures-colors:
    steps:
      - type: gesture_overlay
        radius_px: 60
        color: "#FFD166"
        halo_color: "#EF476FC0"
      - {type: resize, width: 360, height: 800}
```

The `resize` step only keeps these examples small. It comes after the overlay, which has
to be first.

<div class="examples">
<figure><video src="../../media/examples/gestures.mp4" aria-label="Recording of a chat with drawn swipe and tap cues" controls loop muted playsinline preload="metadata"></video><figcaption>A swipe and three taps with <code>motion: standard</code>.</figcaption></figure>
<figure><video src="../../media/examples/gestures-reduced.mp4" aria-label="The same recording with simpler gesture cues" controls loop muted playsinline preload="metadata"></video><figcaption>The same recording with <code>motion: reduced</code> and <code>trail: false</code>.</figcaption></figure>
<figure><video src="../../media/examples/gestures-drag.mp4" aria-label="Recording of a music player with yellow and pink gesture cues" controls loop muted playsinline preload="metadata"></video><figcaption>A tap and a drag with custom <code>color</code> and <code>halo_color</code>.</figcaption></figure>
</div>

### Trim and temporal fade

```yaml
pipelines:
  trim-fade:
    steps:
      - {type: trim, start_seconds: 2.0, duration_seconds: 4.0}
      - {type: temporal_fade, in_seconds: 0.8, out_seconds: 0.8}
      - {type: resize, width: 360, height: 800}
```

<div class="examples">
<figure><video src="../../media/examples/trim-fade.mp4" aria-label="Short chat recording that fades in and out" controls loop muted playsinline preload="metadata"></video><figcaption>Four seconds from the middle, fading in and out.</figcaption></figure>
</div>

### Hold

`hold` keeps the last frame on screen, which gives viewers time to take in the result.

```yaml
pipelines:
  linger:
    steps:
      - {type: gesture_overlay, radius_px: 60}
      - {type: trim, start_seconds: 0, duration_seconds: 4.0}
      - {type: hold, seconds: 2.0}
      - {type: resize, width: 360}
```

<div class="examples">
<figure><video src="../../media/examples/linger.mp4" aria-label="Chat recording that freezes on its last frame before looping" controls loop muted playsinline preload="metadata"></video><figcaption>Four seconds of the recording, then two seconds on its last frame.</figcaption></figure>
</div>

## Output formats

A rendition's `extension` picks the format. Stills can be `.png`, `.jpg`, or `.webp`, and
videos `.mp4`, `.mov`, `.mkv`, `.webm`, `.gif`, or an animated `.webp`.

```yaml
pipelines:
  small-loop:
    frame_rate: 10
    quality: 75
    steps:
      - {type: gesture_overlay, radius_px: 60}
      - {type: trim, start_seconds: 2.0, duration_seconds: 4.0}
      - {type: resize, width: 270}
captures:
  walkthrough:
    # label and test as usual
    artifacts:
      - id: walkthrough
        type: video
        metadata: true
        publish_dir: videos/raw/{locale}
        renditions:
          - {publish_dir: "videos/web/{locale}", pipeline: small-loop, extension: .webp}
          - {publish_dir: "videos/gif/{locale}", pipeline: small-loop, extension: .gif}
```

<div class="examples">
<figure><img src="../../media/examples/small-loop.webp" alt="Looping animated WebP of the chat recording" loading="lazy" /><figcaption>Animated WebP, 54 KB.</figcaption></figure>
<figure><img src="../../media/examples/small-loop.gif" alt="Looping GIF of the chat recording" loading="lazy" /><figcaption>The same clip as a GIF, 228 KB.</figcaption></figure>
</div>

The stills on this page are WebP renditions too. WebP needs libwebp: `cwebp` writes
stills and `img2webp` writes animations. `quality` runs from 0 to 100, and lower values
give smaller files.

Animated WebP and GIF both loop forever, and WebP keeps transparency. A GIF is limited to
256 colors and is usually much larger, so give it a lower `frame_rate` and a smaller size.
It plays at 50 frames per second at most, even if `frame_rate` is higher.

## Process media outside a capture

Run a pipeline against an existing file with the same validation rules:

```shell
aasg process social-video raw.mp4 --metadata raw.metadata.json --output promo.mp4
```

Pass `--theme` only when a pipeline uses a theme-keyed background color. Detailed field
definitions are in the [schema reference](../reference/configuration/#pipelines).
