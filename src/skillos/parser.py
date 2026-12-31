"""Load a skill directory into a validated `Skill`.

Two layouts are accepted:
  1. SKILL.md + metadata.yaml           (SkillOS native)
  2. SKILL.md with YAML frontmatter     (Claude Skills compatible; frontmatter is the metadata)

If both exist, metadata.yaml wins and frontmatter is merged underneath it.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import yaml
from pydantic import ValidationError

from .models import Skill, SkillMetadata


class SkillParseError(Exception):
    pass


def split_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    parts = text.split("\n")
    for i in range(1, len(parts)):
        if parts[i].strip() == "---":
            raw = "\n".join(parts[1:i])
            body = "\n".join(parts[i + 1 :])
            try:
                data = yaml.safe_load(raw) or {}
            except yaml.YAMLError as e:
                raise SkillParseError(f"invalid YAML frontmatter: {e}") from e
            if not isinstance(data, dict):
                raise SkillParseError("frontmatter must be a YAML mapping")
            return data, body.lstrip("\n")
    raise SkillParseError("frontmatter opened with '---' but never closed")


def is_skill_dir(path: Path) -> bool:
    return path.is_dir() and (path / "SKILL.md").is_file()


def find_skill_dirs(path: Path) -> list[Path]:
    """A path is either one skill, or a folder whose sub-folders are skills."""
    path = path.expanduser().resolve()
    if is_skill_dir(path):
        return [path]
    if path.is_dir():
        return sorted(p for p in path.iterdir() if is_skill_dir(p))
    return []


def parse_skill(path: Path) -> Skill:
    path = path.expanduser().resolve()
    skill_md = path / "SKILL.md"
    if not skill_md.is_file():
        raise SkillParseError(f"{path}: missing SKILL.md")

    text = skill_md.read_text(encoding="utf-8")
    front, body = split_frontmatter(text)

    meta: dict = dict(front)
    meta_file = path / "metadata.yaml"
    meta_text = ""
    if meta_file.is_file():
        meta_text = meta_file.read_text(encoding="utf-8")
        try:
            from_file = yaml.safe_load(meta_text) or {}
        except yaml.YAMLError as e:
            raise SkillParseError(f"{meta_file}: invalid YAML: {e}") from e
        if not isinstance(from_file, dict):
            raise SkillParseError(f"{meta_file}: must be a YAML mapping")
        meta.update(from_file)

    # Claude-Skills style frontmatter has only name + description; give it a usable contract.
    meta.setdefault("name", path.name)
    meta.setdefault("outputs", ["result"])
    meta.setdefault("inputs", [{"name": "input", "required": False}])

    try:
        metadata = SkillMetadata.model_validate(meta)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, err['loc'])) or 'metadata'}: {err['msg']}" for err in e.errors())
        raise SkillParseError(f"{path.name}: {problems}") from e

    if not body.strip():
        raise SkillParseError(f"{path.name}: SKILL.md has no instructions")

    digest = hashlib.sha256((meta_text + "\n" + text).encode()).hexdigest()[:16]
    return Skill(metadata=metadata, instructions=body.strip(), path=str(path), content_hash=digest)
