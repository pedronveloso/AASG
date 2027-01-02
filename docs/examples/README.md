# Visual examples

Sources and pipelines for the pictures in the documentation. Rendering them needs no
device:

```shell
uv run python docs/examples/render.py
```

AASG renders every file, so it needs FFmpeg and libwebp (`cwebp` and `img2webp`). It writes to `docs/public/media/examples/`. Commit the
results together with any change to a pipeline, a capture, or the renderer. The YAML
shown in the guides is copied from `aasg.yaml` here, and `tests/test_docs_examples.py`
fails when they differ.

## Provenance and licensing

Everything here is original work released under this repository's Apache-2.0 license.
It contains no third-party frame art, album art, or app assets.

- `captures/` holds screenshots and recordings of PNV Fixtures, a fixture app by this
  project's author, using its generic chat renderer and its music player with the
  generated "Tidelines" cover. People, messages, and tracks are invented. They were taken
  on a Pixel 6 AOSP emulator (API 36) with SystemUI demo mode. Recordings were re-encoded
  to hold their last frame for 1.2 seconds, so the final gesture cue fits.
- `frames/phone/plain/` is a generic handset drawn by `frame.py`.

## Replacing the captures

In a PNV Fixtures checkout, run the `docs-examples` captures for `en`, add `es-ES` and
`ja-JP` for `docs-chat`, and capture `whatsapp-generic` with `--navigation all`. Then:

```shell
python docs/examples/import_captures.py <fixtures>/artifacts
uv run python docs/examples/render.py
```

Swipes injected by a test never show Android's **Show taps** dot, so there is no example
of `show_taps` here.
