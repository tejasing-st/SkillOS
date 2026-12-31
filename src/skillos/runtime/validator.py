"""Contract checks: don't assume a skill succeeded just because the LLM returned text."""

from __future__ import annotations

import json
import re
from typing import Any

from ..models import SUPPORTED_PERMISSIONS, SkillMetadata

FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.S)


class OutputParseError(Exception):
    pass


def parse_json_object(text: str) -> dict:
    """Extract the JSON object from a model reply (bare, or inside a ```json fence)."""
    text = text.strip()
    candidates = [text]
    m = FENCE_RE.search(text)
    if m:
        candidates.insert(0, m.group(1))
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for c in candidates:
        try:
            obj = json.loads(c)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    raise OutputParseError("response is not a JSON object")


def check_permissions(meta: SkillMetadata) -> list[str]:
    bad = [p for p in meta.permissions if p not in SUPPORTED_PERMISSIONS]
    return [f"skill requests unsupported permission '{p}' (allowed: {sorted(SUPPORTED_PERMISSIONS)})" for p in bad]


def check_inputs(meta: SkillMetadata, inputs: dict[str, Any]) -> list[str]:
    return [
        f"missing required input '{name}'"
        for name in meta.required_inputs
        if name not in inputs or inputs[name] in (None, "", [], {})
    ]


def check_outputs(meta: SkillMetadata, outputs: Any) -> list[str]:
    if not isinstance(outputs, dict):
        return ["'outputs' must be a JSON object keyed by output name"]
    errors = []
    for spec in meta.outputs:
        val = outputs.get(spec.name)
        # An empty list or object is a real answer ("no vulnerabilities found"); only a missing
        # value, or blank markdown, means the skill did not produce the output.
        if val is None or (isinstance(val, str) and not val.strip()):
            if spec.required:
                errors.append(f"required output '{spec.name}' is missing or empty")
            continue
        if spec.type == "markdown" and not isinstance(val, str):
            errors.append(f"output '{spec.name}' must be a markdown string, got {type(val).__name__}")
        elif spec.type == "list" and not isinstance(val, list):
            errors.append(f"output '{spec.name}' must be a list, got {type(val).__name__}")
        elif spec.type == "object" and not isinstance(val, dict):
            errors.append(f"output '{spec.name}' must be an object, got {type(val).__name__}")
    return errors
