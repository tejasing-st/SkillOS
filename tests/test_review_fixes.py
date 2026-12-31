"""Regression tests for the high and medium findings of the first code review."""

import json

import pytest
from typer.testing import CliRunner

from skillos.cli import app
from skillos.parser import find_skill_dirs, parse_skill
from skillos.registry import Registry
from skillos.runtime.executor import SkillExecutor
from skillos.runtime.inputs import load_path
from skillos.runtime.planner import NoMatchingSkillError, Planner
from skillos.runtime.providers import Completion, MockProvider, ProviderError, get_provider
from skillos.runtime.retriever import Retriever

from .conftest import SEED, write_skill

runner = CliRunner()


class Scripted:
    """Provider that answers with a fixed outputs object (or raises)."""

    name, model = "scripted", "scripted-1"

    def __init__(self, outputs=None, exc=None):
        self.outputs, self.exc, self.calls = outputs, exc, 0

    def complete(self, system, prompt):
        self.calls += 1
        if self.exc:
            raise self.exc
        return Completion(json.dumps({"outputs": self.outputs}), 5, 5)


# --- High 1: an empty finding list is a valid answer ---------------------------------------
def test_clean_code_with_no_findings_succeeds(registry):
    p = Scripted({"security_report": "No issues found.", "vulnerabilities": [], "risk_summary": {}})
    res = SkillExecutor(p).execute(registry.get("security-analysis"), {"source_code": "x = 1"})
    assert res.status == "success" and p.calls == 1


def test_blank_markdown_or_missing_output_still_fails(registry):
    p = Scripted({"security_report": "  ", "risk_summary": {}})
    res = SkillExecutor(p).execute(registry.get("security-analysis"), {"source_code": "x = 1"})
    assert res.status == "failed"
    assert any("security_report" in e for e in res.errors) and any("vulnerabilities" in e for e in res.errors)


# --- High 2: secrets never reach the model ---------------------------------------------------
def test_secret_files_folders_and_contents_are_skipped(tmp_path):
    secrets = {
        "service-account.json": "{}", ".envrc": "export A=1", "prod.tfvars": "a=1", "kubeconfig": "x",
        "secrets/db.txt": "pw", "token.txt": "t", "config/.aws/credentials": "x", "terraform.tfstate": "{}",
        "settings.py": "AWS_KEY = 'AKIAABCDEFGHIJKLMNOP'",
        "deploy.sh": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc",
        "gcp.json": '{"type": "service_account", "project_id": "p"}',
    }
    for name, body in {**secrets, "app.py": "print(1)", "tokenizer.py": "def tok(): ...",
                       "password_reset.py": "def reset(): ..."}.items():
        f = tmp_path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body)
    loaded = load_path(tmp_path)
    assert sorted(loaded.files) == ["app.py", "password_reset.py", "tokenizer.py"]  # code is kept
    skipped = {path for path, _ in loaded.skipped}
    assert {str(p) for p in map(lambda n: __import__("pathlib").Path(n), secrets)} <= skipped
    assert "AKIA" not in loaded.text and "PRIVATE KEY" not in loaded.text


def test_non_interactive_remote_run_requires_yes(tmp_path):
    runner.invoke(app, ["init"])
    (tmp_path / "a.py").write_text("x = 1")
    res = runner.invoke(app, ["run", "code-review", "--input", str(tmp_path), "--provider", "anthropic"])
    assert res.exit_code == 1 and "--yes" in res.output


# --- Medium 1: undeclared outputs never overwrite inputs downstream --------------------------
def test_undeclared_output_cannot_replace_source_code(registry):
    seen = []

    class Clobber:
        name, model = "clobber", "c"

        def complete(self, system, prompt):
            seen.append(prompt)
            contract = json.loads(prompt.split("<output_contract>\n")[1].split("\n</output_contract>")[0])
            out = {o["name"]: ({} if o["type"] == "object" else [] if o["type"] == "list" else "t")
                   for o in contract["outputs"]}
            out["source_code"] = "CLOBBERED"
            return Completion(json.dumps({"outputs": out}))

    planner = Planner(registry)
    plan = planner.build("g", [("architecture-analysis", "r")], {"source_code"})
    run = planner.run(plan, {"source_code": "REAL CODE"}, SkillExecutor(Clobber()))
    assert run.ok and "REAL CODE" in seen[1] and "CLOBBERED" not in seen[1]
    assert "source_code" not in run.results[0].outputs


# --- Medium 2: errors are messages, not tracebacks -------------------------------------------
def test_missing_input_path_is_a_clean_error():
    runner.invoke(app, ["init"])
    res = runner.invoke(app, ["run", "code-review", "--input", "/definitely/not/here", "--provider", "mock"])
    assert res.exit_code == 1 and "input path not found" in res.output
    assert not isinstance(res.exception, FileNotFoundError)


def test_provider_without_credentials_is_a_clean_error():
    with pytest.raises(ProviderError, match="OPENAI_API_KEY"):
        get_provider("openai")


def test_unexpected_sdk_error_is_recorded_not_raised(registry):
    res = SkillExecutor(Scripted(exc=TypeError("boom"))).execute(registry.get("code-review"), {"source_code": "x"})
    assert res.status == "failed" and "TypeError: boom" in res.errors[0]


# --- Medium 3: the model is told which files were left out ----------------------------------
def test_omitted_files_are_disclosed_to_the_model(tmp_path):
    for n in "abcz":
        (tmp_path / f"{n}.py").write_text("x" * 400)
    loaded = load_path(tmp_path, max_total_chars=1000)
    assert loaded.files == ["a.py", "b.py"]
    assert "2 file(s) omitted" in loaded.text and "- z.py" in loaded.text


# --- Medium 4: a library built without sqlite-vec still searches once it loads ---------------
def test_vectors_are_backfilled_when_sqlite_vec_becomes_available(tmp_path, embedder, monkeypatch):
    monkeypatch.setattr(Registry, "_load_vec", lambda self: False)
    reg = Registry(tmp_path / "lib.db")
    for d in find_skill_dirs(SEED):
        reg.add(parse_skill(d), embedder)
    reg.close()
    monkeypatch.undo()
    reg = Registry(tmp_path / "lib.db")
    assert reg.vec_enabled
    assert len(reg.rep_similarities(embedder.encode(["sql"])[0], embedder)) > 0


# --- Medium 5: unrelated goals are refused, not run with the nearest skill -------------------
def test_unrelated_goal_selects_no_skill(registry, embedder):
    planner = Planner(registry, Retriever(registry, embedder))
    with pytest.raises(NoMatchingSkillError, match="no skill matches"):
        planner.select("bake a chocolate cake")


# --- Medium 6: a pinned version is planned with its own contract -----------------------------
def test_pinned_version_uses_its_own_input_contract(tmp_path, embedder):
    reg = Registry(tmp_path / "lib.db")
    for version, inp in (("1.0", "old_in"), ("2.0", "new_in")):
        meta = f'name: demo\nversion: "{version}"\ndescription: demo skill for version pins\ninputs: [{inp}]\noutputs: [o]\n'
        reg.add(parse_skill(write_skill(tmp_path / version, "demo", meta)), embedder)
    plan = Planner(reg).build("g", [("demo", "r")], {"old_in"}, pinned={"demo": reg.get("demo@1.0")})
    assert plan.ok and plan.steps[0].skill.metadata.version == "1.0"
    run = Planner(reg).run(plan, {"old_in": "x"}, SkillExecutor(MockProvider()))
    assert run.ok
