"""Keep the YAML shown in the documentation equal to the pipelines that drew its pictures."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from aasg.config import load_config

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "docs" / "examples"
GUIDES = ROOT / "docs" / "src" / "content" / "docs" / "guides"


def test_example_configuration_is_valid() -> None:
    assert load_config(EXAMPLES / "aasg.yaml").pipelines


def test_guides_show_the_pipelines_that_rendered_their_examples() -> None:
    examples = yaml.safe_load((EXAMPLES / "aasg.yaml").read_text("utf-8"))["pipelines"]
    shown: dict[str, object] = {}
    for guide in (GUIDES / "rendering.md", GUIDES / "device-frames.md"):
        for block in re.findall(r"```yaml\n(.*?)```", guide.read_text("utf-8"), re.DOTALL):
            for name, pipeline in yaml.safe_load(block).get("pipelines", {}).items():
                if name in examples:
                    shown[name] = pipeline
                    assert pipeline == examples[name], f"{guide.name}: {name}"
    assert set(shown) == set(examples)


def test_guides_reference_exactly_the_committed_media() -> None:
    media = ROOT / "docs" / "public" / "media" / "examples"
    referenced: set[str] = set()
    for guide in GUIDES.glob("*.md"):
        referenced.update(
            re.findall(r'src="\.\./\.\./media/examples/([^"]+)"', guide.read_text("utf-8"))
        )
    assert referenced
    assert referenced == {path.name for path in media.iterdir() if not path.name.startswith(".")}
