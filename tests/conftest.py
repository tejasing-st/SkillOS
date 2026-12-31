from pathlib import Path

import pytest

from skillos.embeddings import HashingEmbedder
from skillos.parser import find_skill_dirs, parse_skill
from skillos.registry import Registry

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "skills"


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLOS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SKILLOS_EMBEDDER", "hashing")
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def embedder():
    return HashingEmbedder()


@pytest.fixture
def registry(tmp_path, embedder):
    reg = Registry(tmp_path / "skills.db")
    for d in find_skill_dirs(SEED):
        reg.add(parse_skill(d), embedder)
    yield reg
    reg.close()


def write_skill(root: Path, name: str, meta: str, body: str = "# Do the thing\n\nInstructions here.") -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "metadata.yaml").write_text(meta)
    (d / "SKILL.md").write_text(body)
    return d
