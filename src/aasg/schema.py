"""The configuration JSON Schema, with field documentation."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any

from aasg.models import CONFIG_SCHEMA_VERSION, AasgConfig


def generate_schema() -> dict[str, Any]:
    schema = AasgConfig.model_json_schema(by_alias=True)
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = f"urn:aasg:configuration:schema:{CONFIG_SCHEMA_VERSION}"
    schema["description"] = (
        "AASG Android capture-to-publish configuration. "
        "Run aasg config validate for full semantic and filesystem validation."
    )
    resource = files("aasg").joinpath("schema_descriptions.json")
    descriptions = json.loads(resource.read_text(encoding="utf-8"))
    for model_name, fields in descriptions.items():
        model = schema if model_name == "AasgConfig" else schema["$defs"][model_name]
        for field, description in fields.items():
            # Fail on stale documentation rather than quietly dropping it.
            model["properties"][field]["description"] = description
    return schema
