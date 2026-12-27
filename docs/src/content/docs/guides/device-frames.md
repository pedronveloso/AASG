---
title: Device frames and licensing
description: Use frame assets with explicit provenance instead of silently bundled artwork.
---

Frame artwork is not bundled with AASG. A `device_frame` pipeline step refers to a
named source and frame ID; AASG records the URL, checksums, and license provenance.

## Remote source

The `device-frames-media` source reads a public index and downloads only the selected
frame, mask, and geometry. Its catalog has no recognized license, so a configuration
must explicitly acknowledge that before a download:

```yaml
frame_sources:
  community:
    kind: device-frames-media
    allow_unlicensed_downloads: true
```

Downloaded artwork does not inherit AASG's Apache-2.0 license. You are responsible for
deciding whether a particular use is permitted.

## Local source

Use a project-local frame pack when you can provide the license yourself:

```yaml
frame_sources:
  product-frames:
    kind: local
    root: frames
    license: "CC-BY-4.0"
```

The pack's `template.json` describes `frame`, `mask`, `screen`, and `frameSize`, plus
SHA-256 checksums for both artwork files. AASG verifies the checksums, image size, and
screen crop bounds before use.

## What `device_frame` does

These examples use a plain phone frame drawn by
[a script in this repository](https://github.com/pedronveloso/AASG/tree/main/docs/examples),
loaded as a local source:

```yaml
frame_sources:
  docs-frames:
    kind: local
    root: frames
    license: Apache-2.0
```

```yaml
pipelines:
  frame:
    steps:
      - {type: device_frame, source: docs-frames, frame: phone/plain}
  frame-background:
    steps:
      - type: device_frame
        source: docs-frames
        frame: phone/plain
        background: "#C9DAF8"
  frame-cropped:
    steps:
      - type: device_frame
        source: docs-frames
        frame: phone/plain
        background: "#C9DAF8"
        crop_to_frame: true
```

<div class="examples">
<figure><img src="../../media/examples/frame.webp" alt="Chat screen inside a dark phone frame" loading="lazy" /><figcaption>Media placed in the frame. Around the handset stays transparent.</figcaption></figure>
<figure><img src="../../media/examples/frame-background.webp" alt="Framed phone on a pale blue canvas" loading="lazy" /><figcaption>With <code>background</code>.</figcaption></figure>
<figure><img src="../../media/examples/frame-cropped.webp" alt="Framed phone filling the pale blue canvas" loading="lazy" /><figcaption>With <code>crop_to_frame: true</code>, the empty margin is removed.</figcaption></figure>
</div>

`fit` decides what happens when the media and the screen have different shapes. Here a
square cover image goes into a tall screen:

```yaml
pipelines:
  frame-contain:
    steps:
      - {type: crop, region: cover}
      - type: device_frame
        source: docs-frames
        frame: phone/plain
        fit: contain
        crop_to_frame: true
  frame-cover:
    steps:
      - {type: crop, region: cover}
      - type: device_frame
        source: docs-frames
        frame: phone/plain
        fit: cover
        crop_to_frame: true
  frame-stretch:
    steps:
      - {type: crop, region: cover}
      - type: device_frame
        source: docs-frames
        frame: phone/plain
        fit: stretch
        crop_to_frame: true
```

<div class="examples">
<figure><img src="../../media/examples/frame-contain.webp" alt="Square artwork letterboxed on a phone screen" loading="lazy" /><figcaption><code>contain</code> shows everything, with black bars.</figcaption></figure>
<figure><img src="../../media/examples/frame-cover.webp" alt="Artwork filling a phone screen, sides cut off" loading="lazy" /><figcaption><code>cover</code>, the default, fills the screen.</figcaption></figure>
<figure><img src="../../media/examples/frame-stretch.webp" alt="Artwork stretched tall on a phone screen" loading="lazy" /><figcaption><code>stretch</code> distorts the media.</figcaption></figure>
</div>

## Manage cache deliberately

Indexes are not silently refreshed. Inspect, fetch, or refresh a remote catalog
explicitly:

```shell
aasg frames list community
aasg frames fetch community android-phone/pixel-8/hazel
aasg frames refresh community
```
