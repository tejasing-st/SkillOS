import pytest

from skillos.parser import SkillParseError, find_skill_dirs, parse_skill
from skillos.registry import IndexMismatchError, Registry

from .conftest import SEED, write_skill

META = """name: demo
version: "1.0"
description: A demo skill that summarizes text for testing.
capabilities: [summarization]
inputs: [text]
outputs: [summary]
"""


def test_all_seed_skills_parse():
    dirs = find_skill_dirs(SEED)
    assert len(dirs) >= 10
    for d in dirs:
        skill = parse_skill(d)
        assert skill.metadata.outputs and skill.instructions


def test_claude_style_frontmatter_skill(tmp_path):
    d = tmp_path / "pdf-helper"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: pdf-helper\ndescription: Extracts tables from PDF files.\n---\n# PDF\nSteps.")
    skill = parse_skill(d)
    assert skill.name == "pdf-helper"
    assert [o.name for o in skill.metadata.outputs] == ["result"]


@pytest.mark.parametrize(
    "bad, msg",
    [
        ("name: Bad Name\ndescription: long enough description\noutputs: [x]", "name"),
        ("name: ok\ndescription: short\noutputs: [x]", "description"),
        ("name: ok\ndescription: long enough description\noutputs: []", "at least one output"),
        ("name: ok\ndescription: long enough description\noutputs: [x]\ndependencies: [ok]", "itself"),
    ],
)
def test_invalid_metadata_is_rejected(tmp_path, bad, msg):
    with pytest.raises(SkillParseError, match=msg):
        parse_skill(write_skill(tmp_path, "s", bad))


def test_add_update_version_lifecycle(tmp_path, embedder):
    reg = Registry(tmp_path / "db.sqlite")
    d = write_skill(tmp_path / "src", "demo", META)
    assert reg.add(parse_skill(d), embedder).status == "added"
    assert reg.add(parse_skill(d), embedder).status == "unchanged"
    (d / "SKILL.md").write_text("# Changed\n\nNew instructions.")
    assert reg.add(parse_skill(d), embedder).status == "updated"
    (d / "metadata.yaml").write_text(META.replace('"1.0"', '"1.10"'))
    assert reg.add(parse_skill(d), embedder).status == "new-version"
    assert reg.versions("demo") == ["1.0", "1.10"]
    assert reg.get("demo").metadata.version == "1.10"  # semantic version order, not string order
    assert reg.get("demo@1.0").metadata.version == "1.0"
    assert reg.count() == 1
    assert reg.remove("demo", "1.10") == 1
    assert reg.get("demo").metadata.version == "1.0"


def test_embedder_mismatch_requires_reindex(tmp_path, embedder):
    from skillos.embeddings import HashingEmbedder

    reg = Registry(tmp_path / "db.sqlite")
    reg.add(parse_skill(write_skill(tmp_path / "src", "demo", META)), embedder)
    other = HashingEmbedder(dim=64)
    with pytest.raises(IndexMismatchError):
        reg.rep_similarities(other.encode(["x"])[0], other)
    assert reg.reindex(other) == 1
    assert reg.rep_similarities(other.encode(["summarize"])[0], other)


def test_large_library_falls_back_to_numpy_scan(registry, embedder, monkeypatch):
    from skillos import registry as reg_mod

    q = embedder.encode(["optimize sql"])[0]
    via_vec = sorted(registry.rep_similarities(q, embedder))
    monkeypatch.setattr(reg_mod, "VEC_MAX_K", 1)
    via_numpy = sorted(registry.rep_similarities(q, embedder))
    assert [r[:3] for r in via_vec] == [r[:3] for r in via_numpy]
    assert all(abs(a[3] - b[3]) < 1e-4 for a, b in zip(via_vec, via_numpy))
