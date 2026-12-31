"""The skill contract and runtime data types.

A skill is two things:
  * instructions (SKILL.md body)  - what the agent knows and how it operates
  * metadata    (metadata.yaml or SKILL.md frontmatter) - what it does, needs and produces

Metadata is what discovery and planning work on; instructions are only loaded
when a skill is actually executed.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

# Permissions the runtime knows how to grant. Anything else is refused at run time.
SUPPORTED_PERMISSIONS = {"read_files"}

OutputType = Literal["markdown", "list", "object"]


class InputSpec(BaseModel):
    name: str
    description: str = ""
    required: bool = True


class OutputSpec(BaseModel):
    name: str
    description: str = ""
    type: OutputType = "markdown"
    required: bool = True


def _normalize_io(items: Any, kind: str) -> list[dict]:
    """Accept either `- source_code` or `- {name: source_code, required: false}`."""
    if items is None:
        return []
    if not isinstance(items, list):
        raise ValueError(f"{kind} must be a list")
    out = []
    for item in items:
        if isinstance(item, str):
            out.append({"name": item})
        elif isinstance(item, dict) and "name" in item:
            out.append(item)
        else:
            raise ValueError(f"invalid {kind} entry: {item!r}")
    return out


class SkillMetadata(BaseModel):
    name: str
    version: str = "1.0"
    description: str
    capabilities: list[str] = Field(default_factory=list)
    inputs: list[InputSpec] = Field(default_factory=list)
    outputs: list[OutputSpec] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError("name must be lowercase letters, digits and dashes (e.g. code-review)")
        return v

    @field_validator("version", mode="before")
    @classmethod
    def _version_str(cls, v: Any) -> str:
        return str(v)

    @field_validator("description")
    @classmethod
    def _desc(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 10:
            raise ValueError("description is too short to be discoverable (min 10 chars)")
        return v

    @field_validator("inputs", mode="before")
    @classmethod
    def _inputs(cls, v: Any) -> list[dict]:
        return _normalize_io(v, "inputs")

    @field_validator("outputs", mode="before")
    @classmethod
    def _outputs(cls, v: Any) -> list[dict]:
        return _normalize_io(v, "outputs")

    @model_validator(mode="after")
    def _contract(self) -> "SkillMetadata":
        if not self.outputs:
            raise ValueError("a skill must declare at least one output")
        if self.name in self.dependencies:
            raise ValueError("a skill cannot depend on itself")
        names = [o.name for o in self.outputs]
        if len(set(names)) != len(names):
            raise ValueError("output names must be unique")
        return self

    @property
    def required_inputs(self) -> list[str]:
        return [i.name for i in self.inputs if i.required]

    @property
    def primary_input(self) -> str | None:
        req = self.required_inputs
        if req:
            return req[0]
        return self.inputs[0].name if self.inputs else None

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}"


class Skill(BaseModel):
    metadata: SkillMetadata
    instructions: str
    path: str
    content_hash: str

    @property
    def name(self) -> str:
        return self.metadata.name

    def summary(self, max_chars: int = 600) -> str:
        """First prose paragraph(s) of the instructions: a cheap 'instructions summary'."""
        lines = []
        for line in self.instructions.splitlines():
            s = line.strip()
            if not s or s.startswith("#") or s.startswith("```"):
                if lines and not s:
                    lines.append(" ")
                continue
            lines.append(s)
            if sum(len(x) for x in lines) > max_chars:
                break
        return " ".join(" ".join(lines).split())[:max_chars]


class SearchHit(BaseModel):
    name: str
    version: str
    description: str
    score: float
    semantic: float = 0.0
    keyword: float = 0.0
    capability: float = 0.0
    matched_capabilities: list[str] = Field(default_factory=list)


class StepResult(BaseModel):
    skill: str
    version: str
    status: Literal["success", "failed", "skipped"]
    outputs: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    duration_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    attempts: int = 0
    dependencies: list[str] = Field(default_factory=list)
    provider: str = ""
    model: str = ""
