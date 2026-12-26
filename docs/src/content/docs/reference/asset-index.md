---
title: Asset index
description: The stable list of published assets for video tools and agents.
---

`aasg capture` and `aasg render` maintain `aasg-index.json` in `project.artifact_root`.
Read it to find published media instead of guessing filenames or reading run logs.

```json
{
  "schema": 1,
  "aasg_version": "0.17.0",
  "updated_at": "2026-01-01T12:00:00+00:00",
  "assets": [
    {
      "path": "videos/raw/en/walkthrough-light.mp4",
      "capture": "walkthrough",
      "artifact": "walkthrough",
      "type": "video",
      "locale": "en",
      "theme": "light",
      "navigation": "ignore",
      "pipeline": null,
      "width": 1080,
      "height": 2400,
      "duration_seconds": 8.4,
      "sha256": "…",
      "metadata": "videos/raw/en/walkthrough-light.metadata.json"
    }
  ]
}
```

| Field | Meaning |
| --- | --- |
| `path` | Published file, relative to the directory that holds the index. |
| `capture`, `artifact`, `type` | Configured capture ID, artifact ID, and `image`, `video`, or `json`. |
| `locale`, `theme`, `navigation` | The variant. `navigation` is `ignore` for captures that do not manage it. |
| `pipeline` | `null` for the captured source, otherwise the rendition's pipeline ID. |
| `width`, `height` | Pixels, or `null` for JSON artifacts. |
| `duration_seconds` | Video duration, otherwise `null`. |
| `sha256` | Checksum of the published file. |
| `metadata` | The published [semantic metadata](../semantic-metadata/) sidecar, or `null`. |

Each successful variant replaces its own entries, so a partial or `--failed` run keeps
the others. Entries whose file was deleted, or whose capture is no longer configured,
are removed the next time the index is written. Dry runs do not write it.

## Metadata sidecars

For artifacts with `metadata: true`, the validated sidecar is published beside the
captured source as `<name>.metadata.json`, with `media` set to the published filename.
Its coordinates describe the source. Renditions have `metadata: null`, because resizing,
cropping, and framing move those coordinates.
