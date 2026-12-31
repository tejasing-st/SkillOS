"""Paths and tunables. Everything can be overridden with environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent


def _bundled(sub: str) -> Path:
    """Seed skills / eval set: inside the wheel, or at the repo root in a dev checkout."""
    installed = PACKAGE_DIR / "_bundled" / sub
    if installed.exists():
        return installed
    return PACKAGE_DIR.parent.parent / sub


@dataclass
class Settings:
    home: Path = field(default_factory=lambda: Path(os.environ.get("SKILLOS_HOME", Path.home() / ".skillos")).expanduser())
    embedder: str = field(default_factory=lambda: os.environ.get("SKILLOS_EMBEDDER", "sentence-transformers"))
    embed_model: str = field(
        default_factory=lambda: os.environ.get("SKILLOS_EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
    )
    # Hybrid ranking weights: alpha * semantic + beta * keyword + gamma * capability
    alpha: float = field(default_factory=lambda: float(os.environ.get("SKILLOS_ALPHA", 0.55)))
    beta: float = field(default_factory=lambda: float(os.environ.get("SKILLOS_BETA", 0.25)))
    gamma: float = field(default_factory=lambda: float(os.environ.get("SKILLOS_GAMMA", 0.20)))
    # Read-only input loader limits
    max_file_bytes: int = 200_000
    max_input_chars: int = 400_000

    @property
    def db_path(self) -> Path:
        return self.home / "skills.db"

    @property
    def traces_path(self) -> Path:
        return self.home / "traces.jsonl"

    @property
    def runs_dir(self) -> Path:
        return self.home / "runs"

    @property
    def seed_skills_dir(self) -> Path:
        return _bundled("skills")

    @property
    def eval_file(self) -> Path:
        return _bundled("eval") / "queries.yaml"

    def ensure(self) -> "Settings":
        self.home.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        return self


def get_settings() -> Settings:
    return Settings()
