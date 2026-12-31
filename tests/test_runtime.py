import json

import pytest

from skillos.models import Skill, SkillMetadata
from skillos.runtime.executor import SkillExecutor
from skillos.runtime.inputs import load_path
from skillos.runtime.planner import Planner, PlanError
from skillos.runtime.providers import Completion, MockProvider
from skillos.runtime.retriever import Retriever
from skillos.runtime.tracing import Tracer
from skillos.parser import parse_skill
from skillos.registry import Registry

from .conftest import write_skill


def test_dependencies_and_data_flow_order(registry):
    plan = Planner(registry).build(
        "g", [("documentation-generator", "r"), ("architecture-analysis", "r")], {"source_code"}
    )
    order = [s.name for s in plan.steps]
    assert plan.ok, plan.issues
    # codebase-exploration pulled in as a hard dependency; docs consume architecture_report
    assert order == ["codebase-exploration", "architecture-analysis", "documentation-generator"]
    assert "architecture-analysis" in plan.steps[2].depends_on


def test_missing_required_input_is_a_plan_issue(registry):
    plan = Planner(registry).build("g", [("debugging-assistant", "r")], {"source_code"})
    assert not plan.ok and "error_description" in plan.issues[0]
    with pytest.raises(PlanError):
        Planner(registry).run(plan, {}, SkillExecutor(MockProvider()))


def test_dependency_cycle_detected(tmp_path, embedder):
    reg = Registry(tmp_path / "db.sqlite")
    for a, b in (("alpha", "beta"), ("beta", "alpha")):
        meta = f"name: {a}\ndescription: skill {a} for cycle testing\noutputs: [{a}_out]\ndependencies: [{b}]\n"
        reg.add(parse_skill(write_skill(tmp_path / "src", a, meta)), embedder)
    plan = Planner(reg).build("g", [("alpha", "r")], set())
    assert any("cycle" in i for i in plan.issues)


def test_heuristic_selection_multi_intent(registry, embedder):
    planner = Planner(registry, Retriever(registry, embedder))
    names = [n for n, _ in planner.select("review code for bugs, then write unit tests and document it")]
    assert "code-review" in names and "test-generation" in names


def test_end_to_end_mock_run_passes_outputs_between_steps(registry, tmp_path):
    tracer = Tracer(tmp_path / "traces.jsonl")
    planner = Planner(registry)
    plan = planner.build("g", [("architecture-analysis", "r")], {"source_code"})
    run = planner.run(plan, {"source_code": "def f(): pass"}, SkillExecutor(MockProvider(), tracer), run_id="t1")
    assert run.ok
    assert "repository_map" in run.context and "architecture_report" in run.context
    traces = tracer.tail()
    assert [t["skill"] for t in traces] == ["codebase-exploration", "architecture-analysis"]
    assert traces[1]["dependencies"] == ["codebase-exploration"]


class FlakyProvider:
    """First reply violates the contract, second reply is valid."""

    name, model = "flaky", "flaky-1"

    def __init__(self):
        self.calls = 0

    def complete(self, system, prompt):
        self.calls += 1
        if self.calls == 1:
            return Completion("Sure! Here is a review: looks fine.", 10, 5)
        assert "failed validation" in prompt
        return Completion(json.dumps({"outputs": {"review_report": "ok", "severity_classification": {"low": 1},
                                                  "recommendations": ["x"]}}), 10, 5)


def test_validation_failure_triggers_repair(registry):
    res = SkillExecutor(FlakyProvider()).execute(registry.get("code-review"), {"source_code": "x = 1"})
    assert res.status == "success" and res.attempts == 2 and res.input_tokens == 20


def test_wrong_output_type_fails_after_retries(registry):
    class Bad:
        name, model = "bad", "bad"

        def complete(self, system, prompt):
            return Completion(json.dumps({"outputs": {"review_report": "x", "severity_classification": "lots",
                                                      "recommendations": "do better"}}))

    res = SkillExecutor(Bad()).execute(registry.get("code-review"), {"source_code": "x"})
    assert res.status == "failed" and any("must be an object" in e for e in res.errors)


def test_unsupported_permission_is_refused():
    meta = SkillMetadata(name="rm", description="dangerous shell skill for tests", outputs=["x"], permissions=["shell"])
    skill = Skill(metadata=meta, instructions="rm -rf", path=".", content_hash="0")
    res = SkillExecutor(MockProvider()).execute(skill, {})
    assert res.status == "failed" and "unsupported permission" in res.errors[0]


def test_input_loader_skips_secrets_and_vendor(tmp_path):
    (tmp_path / "app.py").write_text("print('hi')")
    (tmp_path / ".env").write_text("API_KEY=sk-123")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "lib.js").write_text("x")
    (tmp_path / "big.txt").write_text("x" * 5000)
    loaded = load_path(tmp_path, max_file_bytes=1000)
    assert loaded.files == ["app.py"]
    assert "sk-123" not in loaded.text
    reasons = dict(loaded.skipped)
    assert reasons[".env"] == "possible secret" and "big.txt" in reasons
