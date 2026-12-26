"""Generate the plugin's bundled schema without changing AASG's public contract."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from aasg.schema import generate_schema

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "android-studio-plugin"
SCHEMA = PLUGIN / "src/main/resources/schemas/aasg.schema.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the bundled schema is stale")
    args = parser.parse_args()
    expected = json.dumps(generate_schema(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if args.check:
        if not SCHEMA.exists() or SCHEMA.read_text(encoding="utf-8") != expected:
            print("Bundled IDE schema is stale. Run: uv run python tools/generate_ide_schema.py")
            return 1
        print("Bundled IDE schema matches AASG models and field documentation.")
        return 0
    SCHEMA.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA.write_text(expected, encoding="utf-8")
    print(f"Generated {SCHEMA.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
