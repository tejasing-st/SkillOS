"""Planner: select skills for a goal, resolve dependencies, order them as a DAG, run them.

Selection (which skills?) can be heuristic or LLM-assisted. Ordering is always
deterministic and is never left to the LLM:
  * hard edges  - `dependencies:` declared in metadata (added transitively)
  * data edges  - B consumes an input named like an output A produces (A before B)
Then a topological sort, plus a contract check that every step's required inputs are
available from the user or an upstream step before anything runs.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from ..models import Skill, StepResult
from .retriever import query_terms

if TYPE_CHECKING:
    from ..registry import Registry
    from .executor import SkillExecutor
    from .providers import Provider
    from .retriever import Retriever

CLAUSE_SPLIT = re.compile(r",|;|\band then\b|\bthen\b|\band\b|\balso\b|\bplus\b", re.I)
MIN_CLAUSE_SEMANTIC = 0.35  # a clause must match a skill at least this well to add it
# A goal whose best hybrid score is below MIN_GOAL_SCORE is treated as "no skill fits" instead of
# running the nearest skill anyway. Measured on the bundled library: every eval query's top hit
# scores >= 0.209 and clearly unrelated goals score <= 0.122; 0.15-0.25 is a gray zone (warned).
MIN_GOAL_SCORE = float(os.environ.get("SKILLOS_MIN_SCORE", 0.15))
WEAK_GOAL_SCORE = 0.25


class PlanError(Exception):
    pass


class NoMatchingSkillError(PlanError):
    def __init__(self, goal: str, nearest: list[tuple[str, float]]):
        self.goal, self.nearest = goal, nearest
        near = ", ".join(f"{n} ({s:.2f})" for n, s in nearest) or "none"
        super().__init__(
            f"no skill matches this goal well enough (minimum score {MIN_GOAL_SCORE:.2f}; nearest: {near}). "
            "Rephrase the goal, name skills with `skillos compose`, or add a skill for it."
        )


def _match_reason(prefix: str, score: float) -> str:
    weak = " - weak match, check it fits" if score < WEAK_GOAL_SCORE else ""
    return f"{prefix} (score {score:.2f}{weak})"


@dataclass
class PlanStep:
    skill: Skill
    reason: str
    depends_on: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.skill.name


@dataclass
class Plan:
    goal: str
    steps: list[PlanStep]
    provided_inputs: list[str]
    issues: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "steps": [
                {"skill": s.skill.metadata.ref, "reason": s.reason, "depends_on": s.depends_on} for s in self.steps
            ],
            "provided_inputs": self.provided_inputs,
            "issues": self.issues,
        }


@dataclass
class PlanRun:
    plan: Plan
    results: list[StepResult]
    context: dict[str, Any]

    @property
    def ok(self) -> bool:
        return all(r.status == "success" for r in self.results)


class Planner:
    def __init__(self, registry: "Registry", retriever: "Retriever | None" = None, provider: "Provider | None" = None):
        self.registry = registry
        self.retriever = retriever
        self.provider = provider

    # ---- selection ---------------------------------------------------------------
    def select(self, goal: str, max_skills: int = 4, strategy: str = "heuristic") -> list[tuple[str, str]]:
        if self.retriever is None:
            raise PlanError("a retriever is required to select skills for a goal")
        if strategy == "llm" and self.provider is not None:
            return self._select_llm(goal, max_skills)
        return self._select_heuristic(goal, max_skills)

    def _select_heuristic(self, goal: str, max_skills: int) -> list[tuple[str, str]]:
        """Split the goal into clauses; each clause contributes its best-matching skill."""
        assert self.retriever is not None
        chosen: dict[str, str] = {}
        best = self.retriever.search(goal, k=3)
        if not best or best[0].score < MIN_GOAL_SCORE:
            raise NoMatchingSkillError(goal, [(h.name, h.score) for h in best])
        chosen[best[0].name] = _match_reason("best match for the whole goal", best[0].score)
        clauses = [c.strip() for c in CLAUSE_SPLIT.split(goal) if len(query_terms(c)) >= 2]
        if len(clauses) > 1:
            for clause in clauses:
                hits = self.retriever.search(clause, k=1)
                if hits and hits[0].semantic >= MIN_CLAUSE_SEMANTIC and hits[0].name not in chosen:
                    chosen[hits[0].name] = _match_reason(f'matches "{clause}"', hits[0].score)
        return list(chosen.items())[:max_skills]

    def _select_llm(self, goal: str, max_skills: int) -> list[tuple[str, str]]:
        """LLM picks from retrieved candidates using metadata only (instructions never loaded)."""
        assert self.retriever is not None and self.provider is not None
        candidates = self.retriever.search(goal, k=8)
        if not candidates or candidates[0].score < MIN_GOAL_SCORE:
            raise NoMatchingSkillError(goal, [(h.name, h.score) for h in candidates[:3]])
        cards = []
        for h in candidates:
            m = self.registry.get(h.name).metadata  # type: ignore[union-attr]
            cards.append(
                {
                    "name": m.name,
                    "description": m.description,
                    "capabilities": m.capabilities,
                    "inputs": [i.name for i in m.inputs],
                    "outputs": [o.name for o in m.outputs],
                }
            )
        system = (
            "You select skills for a goal. Choose the smallest set of skills from the candidates that together "
            f"accomplish the goal (at most {max_skills}). Do not order them; ordering is computed separately. "
            'Reply with JSON only: {"skills": ["name", ...], "rationale": "one sentence"}'
        )
        prompt = f"<goal>{goal}</goal>\n<candidate_skills>\n{json.dumps(cards, indent=1)}\n</candidate_skills>"
        completion = self.provider.complete(system, prompt)
        from .validator import parse_json_object

        try:
            obj = parse_json_object(completion.text)
        except Exception:
            return self._select_heuristic(goal, max_skills)
        valid = {c["name"] for c in cards}
        names = [n for n in obj.get("skills", []) if n in valid][:max_skills]
        if not names:
            return self._select_heuristic(goal, max_skills)
        why = str(obj.get("rationale", "selected by LLM planner"))
        return [(n, why) for n in names]

    # ---- DAG construction ---------------------------------------------------------
    def build(
        self,
        goal: str,
        selected: list[tuple[str, str]],
        provided_inputs: set[str],
        resolve_deps: bool = True,
        pinned: dict[str, Skill] | None = None,
    ) -> Plan:
        """Resolve dependencies, order steps and check inputs. `pinned` overrides the latest
        version of a skill (e.g. `run code-review@1.0`), for its contract as well as its execution."""
        pinned = pinned or {}
        skills: dict[str, Skill] = {}
        reasons: dict[str, str] = {}
        issues: list[str] = []
        order_hint: list[str] = []

        def add(name: str, reason: str, chain: tuple[str, ...]) -> None:
            if name in chain:
                issues.append("dependency cycle: " + " -> ".join(chain + (name,)))
                return
            if name in skills:
                return
            skill = pinned.get(name) or self.registry.get(name)
            if skill is None:
                issues.append(f"skill '{name}' is not registered" + (f" (required by {chain[-1]})" if chain else ""))
                return
            if resolve_deps:
                for dep in skill.metadata.dependencies:
                    add(dep, f"dependency of {skill.name}", chain + (name,))
            skills[name] = skill
            reasons[name] = reason
            order_hint.append(name)

        for name, reason in selected:
            add(name, reason, ())

        # Edges: hard dependencies + data flow (producer before consumer).
        producers: dict[str, list[str]] = {}
        for n, s in skills.items():
            for o in s.metadata.outputs:
                producers.setdefault(o.name, []).append(n)
        edges: dict[str, set[str]] = {n: set() for n in skills}  # node -> its prerequisites
        for n, s in skills.items():
            for dep in s.metadata.dependencies:
                if dep in skills:
                    edges[n].add(dep)
        for n, s in skills.items():
            for i in s.metadata.inputs:
                for p in producers.get(i.name, []):
                    if p != n and not self._reaches(edges, p, n):  # skip data edges that would form a cycle
                        edges[n].add(p)

        order = self._toposort(edges, order_hint, issues)

        available = set(provided_inputs)
        steps = []
        for n in order:
            s = skills[n]
            for req in s.metadata.required_inputs:
                if req not in available:
                    issues.append(f"{n}: required input '{req}' is not provided and no earlier step produces it")
            available |= {o.name for o in s.metadata.outputs}
            steps.append(PlanStep(skill=s, reason=reasons[n], depends_on=sorted(edges[n])))
        return Plan(goal=goal, steps=steps, provided_inputs=sorted(provided_inputs), issues=issues)

    @staticmethod
    def _reaches(edges: dict[str, set[str]], start: str, target: str) -> bool:
        """True if `target` is already a (transitive) prerequisite of `start`."""
        stack, seen = [start], set()
        while stack:
            cur = stack.pop()
            if cur == target:
                return True
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(edges.get(cur, ()))
        return False

    @staticmethod
    def _toposort(edges: dict[str, set[str]], hint: list[str], issues: list[str]) -> list[str]:
        remaining = {n: set(p) for n, p in edges.items()}
        rank = {n: i for i, n in enumerate(hint)}
        order: list[str] = []
        while remaining:
            ready = sorted((n for n, p in remaining.items() if not p), key=lambda n: rank.get(n, 0))
            if not ready:
                issues.append("dependency cycle among: " + ", ".join(sorted(remaining)))
                break
            n = ready[0]
            order.append(n)
            del remaining[n]
            for p in remaining.values():
                p.discard(n)
        return order

    # ---- execution ----------------------------------------------------------------
    def run(
        self,
        plan: Plan,
        inputs: dict[str, Any],
        executor: "SkillExecutor",
        run_id: str | None = None,
        on_step: Callable[[PlanStep, StepResult | None], None] | None = None,
    ) -> PlanRun:
        if not plan.ok:
            raise PlanError("plan has unresolved issues:\n- " + "\n- ".join(plan.issues))
        context: dict[str, Any] = dict(inputs)
        failed: set[str] = set()
        results: list[StepResult] = []
        for step in plan.steps:
            if on_step:
                on_step(step, None)
            blocked = [d for d in step.depends_on if d in failed]
            if blocked:
                res = StepResult(
                    skill=step.name,
                    version=step.skill.metadata.version,
                    status="skipped",
                    errors=[f"upstream step failed: {', '.join(blocked)}"],
                    dependencies=step.depends_on,
                )
                failed.add(step.name)
            else:
                step_inputs = {i.name: context[i.name] for i in step.skill.metadata.inputs if i.name in context}
                res = executor.execute(step.skill, step_inputs, {"run_id": run_id, "depends_on": step.depends_on})
                if res.status == "success":
                    context.update(res.outputs)
                else:
                    failed.add(step.name)
            results.append(res)
            if on_step:
                on_step(step, res)
        return PlanRun(plan=plan, results=results, context=context)
