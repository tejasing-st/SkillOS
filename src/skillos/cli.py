"""SkillOS command line interface."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, List, Optional

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from . import __version__
from .config import Settings, get_settings

app = typer.Typer(
    help="SkillOS - discover, compose and execute reusable AI skills with natural language.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode="rich",
)
console = Console()
err = Console(stderr=True)


# ---------------------------------------------------------------------------- helpers
def _settings() -> Settings:
    return get_settings().ensure()


def _registry(s: Settings):
    from .registry import Registry

    return Registry(s.db_path)


def _embedder(s: Settings):
    from .embeddings import get_embedder

    with err.status(f"Loading embedding model ({s.embed_model if s.embedder != 'hashing' else 'hashing'})..."):
        return get_embedder(s.embedder, s.embed_model)


def _retriever(s: Settings, reg):
    from .runtime.retriever import Retriever, Weights

    return Retriever(reg, _embedder(s), Weights(s.alpha, s.beta, s.gamma))


def _fail(msg: str, code: int = 1) -> None:
    err.print(f"[bold red]error:[/] {msg}")
    raise typer.Exit(code)


def _require_skills(reg) -> None:
    if reg.count() == 0:
        _fail("the skill library is empty. Run [bold]skillos init[/] to load the bundled skills, or [bold]skillos add <path>[/].")


def _parse_params(params: list[str]) -> dict[str, str]:
    out = {}
    for p in params:
        if "=" not in p:
            _fail(f"--param must look like key=value, got {p!r}")
        k, v = p.split("=", 1)
        out[k.strip()] = v
    return out


def _gather_inputs(s: Settings, input_path: Optional[Path], text: Optional[str], bind_to: str, params: list[str]) -> dict[str, Any]:
    from .runtime.inputs import load_path

    inputs: dict[str, Any] = {}
    if input_path is not None:
        try:
            loaded = load_path(input_path, s.max_file_bytes, s.max_input_chars)
        except (FileNotFoundError, PermissionError) as e:
            _fail(str(e))
        if not loaded.files:
            _fail(f"no readable text files found under {input_path}")
        err.print(f"[dim]Read {len(loaded.files)} file(s), {loaded.chars:,} chars from {input_path} (read-only) -> '{bind_to}'[/]")
        for path, reason in loaded.skipped[:15]:
            err.print(f"[yellow]  skipped[/] {path} ({reason})")
        if len(loaded.skipped) > 15:
            err.print(f"[yellow]  ... and {len(loaded.skipped) - 15} more skipped[/]")
        inputs[bind_to] = loaded.text
    if text is not None:
        value = sys.stdin.read() if text == "-" else text
        if bind_to in inputs:
            inputs[bind_to] += "\n\n" + value
        else:
            inputs[bind_to] = value
    inputs.update(_parse_params(params))
    return inputs


def _confirm_send(provider, inputs: dict[str, Any], yes: bool) -> None:
    """Input leaves the machine only after an explicit yes: a prompt, or --yes when non-interactive."""
    if yes or provider.name == "mock" or not inputs:
        return
    chars = sum(len(v) if isinstance(v, str) else len(json.dumps(v)) for v in inputs.values())
    if not sys.stdin.isatty():
        _fail(
            f"this would send ~{chars:,} chars of input to {provider.name} ({provider.model}). "
            "In a non-interactive shell, pass --yes to confirm."
        )
    if not typer.confirm(f"Send ~{chars:,} chars of input to {provider.name} ({provider.model})?", default=True):
        raise typer.Exit(1)


def _print_plan(plan) -> None:
    t = Table(title=f"Execution plan: {plan.goal}", show_lines=False)
    t.add_column("#", justify="right")
    t.add_column("skill", no_wrap=True)
    t.add_column("depends on")
    t.add_column("why")
    for i, step in enumerate(plan.steps, 1):
        t.add_row(str(i), step.skill.metadata.ref, ", ".join(step.depends_on) or "-", step.reason)
    console.print(t)
    if plan.issues:
        for issue in plan.issues:
            err.print(f"[red]  plan issue:[/] {issue}")


def _render_value(v: Any) -> str:
    return v if isinstance(v, str) else "```json\n" + json.dumps(v, indent=2) + "\n```"


def _write_report(s: Settings, run_id: str, title: str, results) -> Path:
    run_dir = s.runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    md = [f"# SkillOS run {run_id}", "", f"**Goal:** {title}", ""]
    for r in results:
        md += [f"## {r.skill} v{r.version} - {r.status}", ""]
        if r.errors:
            md += ["**Errors:**", *[f"- {e}" for e in r.errors], ""]
        for name, val in r.outputs.items():
            md += [f"### {name}", "", _render_value(val), ""]
    report = run_dir / "report.md"
    report.write_text("\n".join(md), encoding="utf-8")
    (run_dir / "results.json").write_text(
        json.dumps([r.model_dump() for r in results], indent=2, default=str), encoding="utf-8"
    )
    return report


def _execute_plan(s: Settings, reg, plan, inputs, provider_name, model, yes, out: Optional[Path], as_json: bool) -> None:
    from .runtime.executor import SkillExecutor
    from .runtime.planner import Planner
    from .runtime.providers import ProviderError, get_provider
    from .runtime.tracing import Tracer, new_run_id

    _print_plan(plan)
    if not plan.ok:
        _fail("fix the plan issues above (e.g. supply missing inputs with --param name=value)")
    try:
        provider = get_provider(provider_name, model)
    except ProviderError as e:
        _fail(str(e))
    if provider.name == "mock":
        err.print("[yellow]Using the offline mock provider (no API key found). Outputs are placeholders.[/]")
        err.print("[yellow]Set ANTHROPIC_API_KEY or OPENAI_API_KEY, or pass --provider, for real results.[/]")
    _confirm_send(provider, inputs, yes)

    run_id = new_run_id()
    executor = SkillExecutor(provider, Tracer(s.traces_path))
    status_ctx = {"status": None}

    def on_step(step, res):
        if res is None:
            status_ctx["status"] = err.status(f"Running [bold]{step.name}[/] with {provider.name}:{provider.model} ...")
            status_ctx["status"].__enter__()
            return
        status_ctx["status"].__exit__(None, None, None)
        color = {"success": "green", "failed": "red", "skipped": "yellow"}[res.status]
        err.print(
            f"[{color}]{res.status:>7}[/] {res.skill}  {res.duration_ms} ms  "
            f"tokens in/out {res.input_tokens}/{res.output_tokens}  attempts {res.attempts}"
        )
        for e in res.errors:
            err.print(f"         [red]{e}[/]")

    done: list = []

    def on_step_and_save(step, res):
        on_step(step, res)
        if res is not None:  # save after every step, so a crash or Ctrl-C keeps finished work
            done.append(res)
            _write_report(s, run_id, plan.goal, done)

    try:
        run = Planner(reg).run(plan, inputs, executor, run_id=run_id, on_step=on_step_and_save)
    except BaseException:
        if status_ctx["status"] is not None:
            status_ctx["status"].__exit__(None, None, None)
        if done:
            err.print(f"[yellow]Interrupted. Finished steps saved to {s.runs_dir / run_id / 'report.md'}[/]")
        raise
    report = _write_report(s, run_id, plan.goal, run.results)
    if out:
        out.write_text(report.read_text(encoding="utf-8"), encoding="utf-8")

    if as_json:
        console.print_json(json.dumps({"run_id": run_id, "results": [r.model_dump() for r in run.results]}, default=str))
    else:
        for r in run.results:
            if r.status != "success":
                continue
            body = "\n\n".join(f"### {k}\n\n{_render_value(v)}" for k, v in r.outputs.items())
            console.print(Panel(Markdown(body), title=f"{r.skill} v{r.version}", border_style="green"))
    err.print(f"\nReport: [bold]{out or report}[/]   Trace: {s.traces_path}")
    if not run.ok:
        raise typer.Exit(2)


# ---------------------------------------------------------------------------- commands
def _version_cb(value: bool) -> None:
    if value:
        console.print(f"skillos {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(False, "--version", callback=_version_cb, is_eager=True, help="Show version and exit."),
) -> None:
    """SkillOS - semantic skill discovery & execution."""


@app.command()
def init(seed: bool = typer.Option(True, "--seed/--no-seed", help="Load the bundled starter skills.")) -> None:
    """Create the local library (~/.skillos) and load the bundled starter skills."""
    s = _settings()
    reg = _registry(s)
    console.print(f"Library: [bold]{s.db_path}[/]")
    if seed:
        _add_paths(s, reg, [s.seed_skills_dir])
    console.print(f"\n[green]Ready.[/] {reg.count()} skills indexed. Try: [bold]skillos search \"review code for security issues\"[/]")


def _add_paths(s: Settings, reg, paths: list[Path]) -> int:
    from .parser import SkillParseError, find_skill_dirs, parse_skill
    from .registry import IndexMismatchError

    dirs = [d for p in paths for d in find_skill_dirs(p)]
    if not dirs:
        _fail("no skills found (a skill is a folder containing SKILL.md)")
    embedder = _embedder(s)
    t = Table(show_header=True)
    t.add_column("skill", no_wrap=True)
    t.add_column("version")
    t.add_column("status")
    failures = 0
    for d in dirs:
        try:
            skill = parse_skill(d)
            res = reg.add(skill, embedder)
            color = {"unchanged": "dim", "added": "green", "updated": "cyan", "new-version": "magenta"}[res.status]
            t.add_row(res.name, res.version, f"[{color}]{res.status}[/]")
        except (SkillParseError, IndexMismatchError) as e:
            failures += 1
            t.add_row(d.name, "-", f"[red]error: {e}[/]")
    console.print(t)
    return failures


@app.command()
def add(paths: List[Path] = typer.Argument(..., help="Skill folder(s), or folder(s) containing skill folders.")) -> None:
    """Register (or update) skills from SKILL.md + metadata.yaml folders."""
    s = _settings()
    if _add_paths(s, _registry(s), paths):
        raise typer.Exit(1)


@app.command("list")
def list_cmd(
    all_versions: bool = typer.Option(False, "--all-versions", help="Show every stored version."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """List registered skills."""
    s = _settings()
    reg = _registry(s)
    skills = reg.list(all_versions=all_versions)
    if as_json:
        console.print_json(json.dumps([sk.metadata.model_dump() for sk in skills]))
        return
    if not skills:
        console.print("No skills yet. Run [bold]skillos init[/] or [bold]skillos add <path>[/].")
        return
    t = Table(title=f"{len(skills)} skill(s)")
    t.add_column("name", style="bold", no_wrap=True)
    t.add_column("version", no_wrap=True)
    t.add_column("description")
    for sk in skills:
        m = sk.metadata
        desc = m.description.split(". ")[0].rstrip(".")
        t.add_row(m.name, m.version, desc if len(desc) <= 90 else desc[:87] + "...")
    console.print(t)


@app.command()
def show(
    ref: str = typer.Argument(..., help="name or name@version"),
    instructions: bool = typer.Option(False, "--instructions", "-i", help="Also print SKILL.md instructions."),
) -> None:
    """Show a skill's contract (and optionally its instructions)."""
    s = _settings()
    reg = _registry(s)
    sk = reg.get(ref)
    if sk is None:
        _fail(f"skill '{ref}' not found")
    m = sk.metadata
    lines = [
        f"**{m.name}** v{m.version}   (versions: {', '.join(reg.versions(m.name))})",
        "",
        m.description,
        "",
        f"**Capabilities:** {', '.join(m.capabilities) or '-'}",
        f"**Inputs:** " + (", ".join(f"{i.name}{'' if i.required else ' (optional)'}" for i in m.inputs) or "-"),
        f"**Outputs:** " + ", ".join(f"{o.name} ({o.type})" for o in m.outputs),
        f"**Dependencies:** {', '.join(m.dependencies) or '-'}",
        f"**Permissions:** {', '.join(m.permissions) or 'none'}",
        f"**Tags:** {', '.join(m.tags) or '-'}",
        f"**Path:** `{sk.path}`",
    ]
    console.print(Panel(Markdown("\n".join(lines)), title="skill"))
    if instructions:
        console.print(Panel(Markdown(sk.instructions), title="SKILL.md"))


@app.command()
def remove(
    name: str,
    version: Optional[str] = typer.Option(None, "--version", help="Remove only this version."),
    yes: bool = typer.Option(False, "--yes", "-y"),
) -> None:
    """Remove a skill (all versions unless --version)."""
    s = _settings()
    reg = _registry(s)
    if not reg.versions(name):
        _fail(f"skill '{name}' not found")
    if not yes and not typer.confirm(f"Remove {name}{'@' + version if version else ' (all versions)'}?"):
        raise typer.Exit(1)
    n = reg.remove(name, version)
    console.print(f"Removed {n} version(s) of {name}.")


@app.command()
def reindex() -> None:
    """Rebuild keyword and vector indexes (e.g. after changing SKILLOS_EMBED_MODEL)."""
    s = _settings()
    reg = _registry(s)
    n = reg.reindex(_embedder(s))
    console.print(f"Re-indexed {n} skill version(s).")


@app.command()
def search(
    query: str = typer.Argument(..., help='What you need, e.g. "find security issues in a python repo"'),
    k: int = typer.Option(5, "-k", help="Number of results."),
    mode: str = typer.Option("hybrid", help="hybrid | semantic | keyword | capability"),
    capability: List[str] = typer.Option([], "--cap", help="Require a capability (repeatable), e.g. --cap security_review"),
    explain: bool = typer.Option(False, "--explain", "-e", help="Show score components and matched capabilities."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Discover skills with natural language (hybrid semantic + BM25 + capability ranking)."""
    from .registry import IndexMismatchError

    s = _settings()
    reg = _registry(s)
    _require_skills(reg)
    try:
        hits = _retriever(s, reg).search(query, k=k, mode=mode, required_capabilities=capability)  # type: ignore[arg-type]
    except (ValueError, IndexMismatchError) as e:
        _fail(str(e))
    if as_json:
        console.print_json(json.dumps([h.model_dump() for h in hits]))
        return
    t = Table(title=f'"{query}"  ({mode})')
    t.add_column("#", justify="right")
    t.add_column("skill", style="bold", no_wrap=True)
    t.add_column("score", justify="right")
    if explain:
        t.add_column("semantic", justify="right")
        t.add_column("keyword", justify="right")
        t.add_column("capability", justify="right")
        t.add_column("matched capabilities")
    else:
        t.add_column("description", max_width=70)
    for i, h in enumerate(hits, 1):
        row = [str(i), h.name, f"{h.score:.3f}"]
        if explain:
            row += [f"{h.semantic:.3f}", f"{h.keyword:.3f}", f"{h.capability:.3f}", ", ".join(h.matched_capabilities) or "-"]
        else:
            row.append(h.description)
        t.add_row(*row)
    console.print(t)
    if explain:
        console.print(f"[dim]score = {s.alpha}*semantic + {s.beta}*keyword + {s.gamma}*capability[/]")


InputOpt = typer.Option(None, "--input", "-i", help="File or directory to read (read-only).")
TextOpt = typer.Option(None, "--text", "-t", help="Text input; '-' reads stdin.")
ParamOpt = typer.Option([], "--param", "-p", help="Extra named input, key=value (repeatable).")
ProviderOpt = typer.Option("auto", "--provider", help="auto | anthropic | openai | mock")
ModelOpt = typer.Option(None, "--model", help="Override the provider's default model.")
YesOpt = typer.Option(False, "--yes", "-y", help="Don't ask before sending input to the LLM.")
OutOpt = typer.Option(None, "--out", "-o", help="Also write the markdown report here.")


@app.command()
def run(
    ref: str = typer.Argument(..., help="Skill name or name@version."),
    input: Optional[Path] = InputOpt,
    text: Optional[str] = TextOpt,
    param: List[str] = ParamOpt,
    input_as: Optional[str] = typer.Option(None, "--input-as", help="Input name to bind --input/--text to (default: the skill's primary input)."),
    no_deps: bool = typer.Option(False, "--no-deps", help="Don't run declared dependencies first."),
    provider: str = ProviderOpt,
    model: Optional[str] = ModelOpt,
    yes: bool = YesOpt,
    out: Optional[Path] = OutOpt,
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Execute one skill (its declared dependencies run first)."""
    from .runtime.planner import Planner

    s = _settings()
    reg = _registry(s)
    skill = reg.get(ref)
    if skill is None:
        _fail(f"skill '{ref}' not found. Try: skillos search \"...\"")
    bind = input_as or skill.metadata.primary_input or "input"
    inputs = _gather_inputs(s, input, text, bind, param)
    if not inputs and skill.metadata.required_inputs:
        _fail(f"{skill.name} needs input: {', '.join(skill.metadata.required_inputs)}. Use --input PATH, --text or --param.")
    pinned = {skill.name: skill} if "@" in ref else None
    plan = Planner(reg).build(
        f"run {skill.metadata.ref}", [(skill.name, "requested")], set(inputs), resolve_deps=not no_deps, pinned=pinned
    )
    _execute_plan(s, reg, plan, inputs, provider, model, yes, out, as_json)


def _plan_for_goal(s: Settings, reg, goal: str, provided: set[str], planner_kind: str, max_skills: int, provider_name: str, model):
    from .runtime.planner import NoMatchingSkillError, Planner
    from .runtime.providers import ProviderError, get_provider

    try:
        provider = get_provider(provider_name, model) if planner_kind == "llm" else None
    except ProviderError as e:
        _fail(str(e))
    if planner_kind == "llm" and provider is not None and provider.name == "mock":
        err.print("[yellow]LLM planner needs a real provider; falling back to heuristic selection.[/]")
        planner_kind = "heuristic"
    planner = Planner(reg, _retriever(s, reg), provider)
    try:
        selected = planner.select(goal, max_skills=max_skills, strategy=planner_kind)
    except NoMatchingSkillError as e:
        _fail(str(e))
    if not selected:
        _fail("no relevant skills found for this goal")
    return planner.build(goal, selected, provided)


PlannerOpt = typer.Option("heuristic", "--planner", help="heuristic (offline) | llm (LLM selects from retrieved candidates)")


@app.command()
def plan(
    goal: str = typer.Argument(..., help="What you want done."),
    input_as: str = typer.Option("source_code", "--input-as", help="Name of the input you will provide."),
    param: List[str] = typer.Option([], "--param", "-p", help="Names (or key=value) of extra inputs you will provide."),
    planner: str = PlannerOpt,
    max_skills: int = typer.Option(4, "--max-skills"),
    provider: str = ProviderOpt,
    model: Optional[str] = ModelOpt,
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Preview the dependency-aware execution plan for a goal (nothing is executed)."""
    s = _settings()
    reg = _registry(s)
    _require_skills(reg)
    provided = {input_as} | {p.split("=", 1)[0] for p in param}
    p = _plan_for_goal(s, reg, goal, provided, planner, max_skills, provider, model)
    if as_json:
        console.print_json(json.dumps(p.to_dict()))
    else:
        _print_plan(p)
        if p.ok:
            console.print(f"[dim]Run it with: skillos do \"{goal}\" --input <path>[/]")


@app.command()
def do(
    goal: str = typer.Argument(..., help="What you want done, in plain language."),
    input: Optional[Path] = InputOpt,
    text: Optional[str] = TextOpt,
    param: List[str] = ParamOpt,
    input_as: str = typer.Option("source_code", "--input-as", help="Input name to bind --input/--text to."),
    planner: str = PlannerOpt,
    max_skills: int = typer.Option(4, "--max-skills"),
    provider: str = ProviderOpt,
    model: Optional[str] = ModelOpt,
    yes: bool = YesOpt,
    out: Optional[Path] = OutOpt,
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Discover skills for a goal, plan them as a DAG and execute them end to end."""
    s = _settings()
    reg = _registry(s)
    _require_skills(reg)
    inputs = _gather_inputs(s, input, text, input_as, param)
    p = _plan_for_goal(s, reg, goal, set(inputs), planner, max_skills, provider, model)
    _execute_plan(s, reg, p, inputs, provider, model, yes, out, as_json)


@app.command()
def compose(
    skills: List[str] = typer.Argument(..., help="Skills to combine, e.g. code-review test-generation documentation-generator"),
    input: Optional[Path] = InputOpt,
    text: Optional[str] = TextOpt,
    param: List[str] = ParamOpt,
    input_as: str = typer.Option("source_code", "--input-as"),
    provider: str = ProviderOpt,
    model: Optional[str] = ModelOpt,
    yes: bool = YesOpt,
    out: Optional[Path] = OutOpt,
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the plan only."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Combine named skills into one workflow (order is derived from dependencies and data flow)."""
    from .runtime.planner import Planner

    s = _settings()
    reg = _registry(s)
    inputs = _gather_inputs(s, input, text, input_as, param) if not dry_run else {input_as: "", **_parse_params(param)}
    p = Planner(reg).build("compose " + " + ".join(skills), [(n, "requested") for n in skills], set(inputs))
    if dry_run:
        _print_plan(p)
        return
    _execute_plan(s, reg, p, inputs, provider, model, yes, out, as_json)


@app.command()
def traces(n: int = typer.Option(20, "-n", help="How many recent executions.")) -> None:
    """Show recent execution traces (status, latency, tokens, dependencies)."""
    from .runtime.tracing import Tracer

    s = _settings()
    rows = Tracer(s.traces_path).tail(n)
    if not rows:
        console.print("No executions recorded yet.")
        return
    t = Table(title=str(s.traces_path))
    for col in ("time", "run", "skill", "status", "ms", "tok in", "tok out", "tries", "model", "deps"):
        t.add_column(col, no_wrap=col in ("skill", "status", "run"))
    for r in rows:
        color = {"success": "green", "failed": "red"}.get(r.get("status"), "yellow")
        t.add_row(
            str(r.get("ts", ""))[5:16].replace("T", " "), str(r.get("run_id", ""))[-6:], r.get("skill", ""), f"[{color}]{r.get('status')}[/]",
            str(r.get("duration_ms", "")), str(r.get("input_tokens", "")), str(r.get("output_tokens", "")),
            str(r.get("attempts", "")), str(r.get("model", "")), ", ".join(r.get("dependencies") or []) or "-",
        )
    console.print(t)
    ok = sum(1 for r in rows if r.get("status") == "success")
    console.print(f"[dim]success rate (last {len(rows)}): {ok / len(rows):.0%}[/]")


@app.command("eval")
def eval_cmd(
    file: Optional[Path] = typer.Option(None, "--file", "-f", help="Labeled query YAML (default: bundled eval set)."),
    k: int = typer.Option(3, "-k"),
    mode: str = typer.Option("all", help="all | hybrid | semantic | keyword | capability"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Show per-query misses for hybrid."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Measure retrieval quality (Recall@K, MRR, NDCG@K) for each ranking mode."""
    from .evaluation import evaluate, load_queries
    from .runtime.retriever import MODES

    s = _settings()
    reg = _registry(s)
    _require_skills(reg)
    queries = load_queries(file or s.eval_file)
    retriever = _retriever(s, reg)
    modes = list(MODES) if mode == "all" else [mode]
    results = [evaluate(retriever, queries, k, m) for m in modes]
    if as_json:
        console.print_json(json.dumps([{x: y for x, y in r.items() if x != "per_query"} for r in results]))
        return
    t = Table(title=f"Retrieval quality on {len(queries)} labeled queries")
    for col in ("mode", f"Recall@{k}", "MRR", f"NDCG@{k}", "Hit@1"):
        t.add_column(col, justify="right")
    for r in results:
        t.add_row(r["mode"], f"{r[f'recall@{k}']:.3f}", f"{r['mrr']:.3f}", f"{r[f'ndcg@{k}']:.3f}", f"{r['hit@1']:.3f}")
    console.print(t)
    if verbose:
        hybrid = next((r for r in results if r["mode"] == "hybrid"), results[0])
        for q in hybrid["per_query"]:
            if q["rr"] < 1.0:
                console.print(f"[yellow]miss@1[/] {q['query']!r} -> {q['top']}")


@app.command()
def doctor() -> None:
    """Check the environment: Python, SQLite extensions, embedding model, API keys."""
    import os
    import platform
    import sqlite3

    from .runtime.providers import resolve_provider_name

    s = get_settings()
    ok = True

    def line(good: bool, label: str, detail: str = "") -> None:
        nonlocal ok
        ok = ok and good
        console.print(f"{'[green]ok[/]  ' if good else '[red]FAIL[/]'} {label} [dim]{detail}[/]")

    line(sys.version_info >= (3, 10), "Python >= 3.10", platform.python_version())
    line(True, "SQLite", sqlite3.sqlite_version)
    try:
        c = sqlite3.connect(":memory:")
        c.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        line(True, "FTS5 (BM25 keyword search)")
    except Exception as e:
        line(False, "FTS5 (BM25 keyword search)", str(e))
    try:
        import sqlite_vec

        c = sqlite3.connect(":memory:")
        c.enable_load_extension(True)
        sqlite_vec.load(c)
        line(True, "sqlite-vec", c.execute("select vec_version()").fetchone()[0])
    except Exception as e:
        console.print(f"[yellow]warn[/] sqlite-vec unavailable ({e}); falling back to numpy vector search")
    try:
        emb = _embedder(s)
        line(True, "embedding model", f"{emb.name} (dim {emb.dim})")
    except Exception as e:
        line(False, "embedding model", str(e))
    line(True, "library", f"{s.db_path} ({'exists' if s.db_path.exists() else 'not created yet: run skillos init'})")
    prov = resolve_provider_name("auto")
    has_key = prov != "mock"
    console.print(
        f"{'[green]ok[/]  ' if has_key else '[yellow]warn[/]'} LLM provider (auto) -> {prov} "
        + ("" if has_key else "[dim](set ANTHROPIC_API_KEY or OPENAI_API_KEY for real execution)[/]")
    )
    raise typer.Exit(0 if ok else 1)


if __name__ == "__main__":  # pragma: no cover
    app()
