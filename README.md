# SkillOS

**Semantic skill discovery and execution, from your terminal.**

SkillOS is a local-first library of reusable AI *skills*. Describe a goal in plain language and SkillOS
finds the right skills, works out the order they must run in, executes them with an LLM, validates every
output against the skill's contract, and records a trace of what happened.

```text
$ skillos plan "Analyze this repository, identify architectural problems, and generate documentation"

 #  skill                        depends on                                   why
 1  codebase-exploration@1.0     -                                            dependency of architecture-analysis
 2  architecture-analysis@1.0    codebase-exploration                         best match for the whole goal (score 0.65)
 3  documentation-generator@1.0  architecture-analysis, codebase-exploration  matches "generate documentation" (score 0.82)
```

It is a small skill-orchestration platform, not only a search engine:

```text
goal ─▶ hybrid retrieval ─▶ rank ─▶ resolve dependencies ─▶ DAG plan ─▶ execute ─▶ validate ─▶ trace
       (semantic+BM25+capability)        (metadata + data flow)          (LLM)     (contract)   (JSONL)
```

---

## Install

Requires **Python 3.10+** (macOS, Linux or WSL). The first install downloads PyTorch for local
embeddings, roughly 1-2 GB and a few minutes.

**Option A: install script** (creates an isolated virtualenv and puts `skillos` in `~/.local/bin`)

```bash
curl -fsSL https://raw.githubusercontent.com/tejasing-st/SkillOS/main/scripts/install.sh | bash
```

**Option B: pipx or uv**

```bash
pipx install git+https://github.com/tejasing-st/SkillOS.git
# or
uv tool install git+https://github.com/tejasing-st/SkillOS.git
```

**Option C: from source** (for development)

```bash
git clone https://github.com/tejasing-st/SkillOS.git && cd SkillOS
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

Then check the environment and create your library:

```bash
skillos doctor      # Python, SQLite FTS5, sqlite-vec, embedding model, API keys
skillos init        # creates ~/.skillos and indexes the 11 bundled skills
```

`skillos init` downloads the embedding model (`all-MiniLM-L6-v2`, ~90 MB) on first use. After that,
search runs fully offline.

### Connect an LLM (needed for real execution)

Search and planning are local. **Running** a skill calls an LLM. Pick one:

```bash
# Anthropic (default when available), Claude Opus 5.6
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart

# OpenAI
export OPENAI_API_KEY=sk-...
```

Without a key, SkillOS uses an offline **mock** provider: the whole pipeline (planning, execution,
validation, tracing) still runs, but outputs are placeholders. Pick a provider or model explicitly
with `--provider anthropic|openai|mock` and `--model <id>`.

---

## Quick start

The four core commands:

```bash
skillos add ./skills/code-review                   # register (or update) a skill
skillos list                                       # what's in the library
skillos search "review code for security issues"   # natural-language discovery
skillos run code-review --input ./src              # execute a skill on your code
```

### Scenario 1: semantic discovery

```bash
skillos search "Find a skill that can help me identify security issues in a Python repository" --explain
```

```text
 #  skill                 score  semantic  keyword  capability  matched capabilities
 1  security-analysis     0.425     0.451    0.340       0.458  vulnerability detection
 2  code-review           0.412     0.424    0.400       0.395  -
 3  codebase-exploration  0.331     0.403    0.227       0.263  -
```

Matching does not depend on exact words: `"why does my app crash with a KeyError"` returns
`debugging-assistant`, and `"my query is slow"` returns `sql-optimization`.

### Scenario 2: run a single skill

`examples/sample-app` is a small, deliberately flawed app included in this repo (clone it to follow
along, or point `--input` at your own code).

```bash
skillos run code-review --input examples/sample-app -p focus="performance and maintainability"
```

SkillOS reads the files read-only, loads the skill's instructions, calls the LLM, checks that
`review_report`, `severity_classification` (object) and `recommendations` (list) all came back with the
right types, prints the report and saves it under `~/.skillos/runs/<run-id>/report.md`.

### Scenario 3: multi-skill orchestration

```bash
skillos do "Analyze this codebase and generate architecture documentation with recommendations" \
  --input examples/sample-app --out ARCHITECTURE.md
```

SkillOS selects `architecture-analysis` and `documentation-generator`, pulls in
`codebase-exploration` because `architecture-analysis` declares it as a dependency, orders the three
as a DAG, and passes each step's outputs (`repository_map`, then `architecture_report`) into the next.

To combine skills you name yourself:

```bash
skillos compose code-review test-generation documentation-generator --input ./src
```

`test-generation` runs after `code-review` because it consumes `review_report`. Order comes from the
contracts, not from the argument order.

---

## Command reference

| Command | What it does |
| --- | --- |
| `skillos init [--no-seed]` | Create `~/.skillos/skills.db` and index the bundled skills |
| `skillos add PATH...` | Register skills (a skill folder, or a folder of skill folders). Re-adding updates it; a new `version` is stored alongside the old one |
| `skillos list [--all-versions] [--json]` | List skills |
| `skillos show NAME[@VERSION] [-i]` | Show a skill's contract; `-i` prints its instructions |
| `skillos remove NAME [--version V]` | Remove a skill |
| `skillos search QUERY [-k N] [--mode M] [--cap C] [--explain]` | Hybrid search. Modes: `hybrid`, `semantic`, `keyword`, `capability`. `--cap security_review` requires a capability |
| `skillos run SKILL [--input PATH] [--text T] [-p k=v]` | Execute one skill (its dependencies run first unless `--no-deps`) |
| `skillos plan GOAL [--planner heuristic\|llm]` | Preview the execution plan without running anything |
| `skillos do GOAL --input PATH` | Discover, plan and execute end to end |
| `skillos compose S1 S2 ... --input PATH [--dry-run]` | Run named skills as one workflow |
| `skillos traces [-n N]` | Recent executions: status, latency, tokens, attempts, dependencies |
| `skillos eval [-k K] [--mode all] [-v]` | Measure retrieval quality (Recall@K, MRR, NDCG@K) |
| `skillos reindex` | Rebuild indexes after changing the embedding model |
| `skillos doctor` | Check the environment |

Inputs: `--input` reads a file or directory (read-only) into the skill's primary input (`source_code`
for most skills; change it with `--input-as`). `--text "..."` or `--text -` (stdin) passes text.
`-p name=value` supplies any other named input, for example
`skillos run debugging-assistant --text - -p source_code="$(cat app.py)" < error.log`.

---

## Writing a skill

A skill is a folder with two files:

```text
my-skill/
├── SKILL.md        # instructions: methodology, definitions, output format, constraints
└── metadata.yaml   # contract: what it does, needs and produces
```

```yaml
# metadata.yaml
name: code-review                 # lowercase-with-dashes, unique
version: "1.0"                    # a new version is stored next to old ones; `name@1.0` pins one
description: >
  Reviews source code for bugs, maintainability, security vulnerabilities and performance issues.
capabilities: [code_analysis, security_review, bug_detection]
inputs:
  - source_code                   # plain string = required input
  - name: focus                   # or a mapping, to mark it optional or describe it
    required: false
outputs:
  - review_report                 # default type: markdown
  - name: severity_classification
    type: object                  # markdown | list | object, checked at run time
  - name: recommendations
    type: list
dependencies: []                  # skills that must run first (resolved transitively)
tags: [development, security]
permissions: [read_files]         # the only permission the runtime grants today
```

Then run `skillos add ./my-skill`. You don't need to change any code.

**Composition happens through names.** If skill B lists an input named the same as an output of
skill A, B runs after A and receives that output. Keep input and output names consistent across
your library (`source_code`, `review_report`, `architecture_report`, ...).

**Claude-Skills-style folders work too:** a `SKILL.md` with `name` and `description` YAML frontmatter
and no `metadata.yaml` is accepted, with a generic `input` and `result` contract.

---

## How it works

```text
src/skillos/
├── models.py          skill contract (Pydantic): metadata, inputs/outputs, step results
├── parser.py          SKILL.md + metadata.yaml / frontmatter -> validated Skill
├── registry.py        SQLite: versions, FTS5 keyword index, sqlite-vec vectors
├── embeddings.py      sentence-transformers (default) or hashing (tests)
├── evaluation.py      Recall@K, MRR, NDCG@K
├── cli.py             Typer CLI
└── runtime/
    ├── retriever.py   hybrid ranking
    ├── planner.py     skill selection, dependency resolution, DAG ordering, plan execution
    ├── executor.py    prompt assembly, LLM call, repair-on-invalid-output
    ├── validator.py   input / output / permission contract checks
    ├── providers.py   anthropic | openai | mock
    ├── inputs.py      read-only, size-limited file loader
    └── tracing.py     JSONL execution traces
```

**Ingestion.** Each skill is stored with several small embedded representations: its description,
its capability list, each capability on its own, a summary of its instructions, and its I/O contract.
Small, focused texts retrieve better than one large chunk, and discovery never loads full instructions.

**Retrieval.**

```text
score = 0.55 · semantic + 0.25 · keyword + 0.20 · capability
```

- *semantic*: highest cosine similarity between the query and any representation (sqlite-vec KNN).
- *keyword*: SQLite FTS5 BM25 with Porter stemming, normalized by the best BM25 score and then
  multiplied by query-term coverage, so a single incidental word can't score 1.0.
- *capability*: highest similarity to a single capability phrase; set to 1.0 when the capability is
  required with `--cap`.

Weights can be overridden with `SKILLOS_ALPHA`, `SKILLOS_BETA` and `SKILLOS_GAMMA`.

**Planning.** Selection decides *which* skills; ordering is always deterministic.

- `heuristic` (default, offline): the best skill for the whole goal, plus the best skill for each
  clause of the goal (split on commas, "and" and "then") that matches with semantic similarity ≥ 0.35.
- `llm`: the LLM chooses from the top retrieved candidates, seeing only their metadata.

If the best match for the whole goal scores below 0.15, SkillOS refuses and lists the nearest skills
instead of running something irrelevant. Between 0.15 and 0.25 it runs, but marks the match as weak.
On the bundled library every eval query's top hit scores at least 0.21 and clearly unrelated goals
("translate this poem") score at most 0.12. The ranges overlap a little, so a weak match is worth a
look. Change the cutoff with `SKILLOS_MIN_SCORE`.

The planner then adds declared dependencies transitively, adds data-flow edges (a producer runs
before its consumer), sorts topologically, reports cycles, and checks before running anything that
every step's required inputs come from you or from an earlier step.

**Execution and validation.** Each skill gets a system prompt containing its instructions and must
return a JSON object with every declared output. The validator checks presence and type; an empty
list or object is a valid answer (for example, "no vulnerabilities found"). If validation fails, the
request is retried once with the exact validation errors added. Only declared outputs are passed to
later steps, so a stray key can never overwrite your input. If a step fails, only the steps that depend
on it are skipped. The report is saved after every step, so an error or Ctrl-C keeps finished work.

**Security model.** A skill is instructions only. It gets no shell, no tools and no filesystem
access. Its inputs are text that you explicitly supply. The input loader is read-only and skips:

- credential files by name: `.env*`, `.envrc`, keys and certificates (`*.pem`, `*.key`, `id_rsa*`, ...),
  `service-account*.json`, `*.tfvars`, `*.tfstate`, `kubeconfig`, `.npmrc`, `.netrc`, `.git-credentials`;
- data and config files whose names contain `secret`, `token`, `password` or `credential`
  (source files such as `tokenizer.py` are still read);
- everything under `secrets/`, `.ssh/`, `.aws/`, `.kube/`, `.gnupg/`, `.docker/`;
- any file whose content holds a private key, an AWS, GitHub, Slack, Google, Anthropic or OpenAI key,
  or a GCP service-account JSON;
- symlinks, binaries and vendor folders (`node_modules`, `.venv`, `.git`, ...).

It enforces per-file and total size limits and lists every skipped file. If the total limit drops
files, the model is told which ones, so it does not present a partial view as complete. Before sending
input to a remote LLM, SkillOS asks for confirmation. In scripts and CI there is nobody to ask, so pass
`--yes`; without it the run stops. Skills that request a permission the runtime does not grant are refused.

**Note:** running a skill with `anthropic` or `openai` sends the selected files to that provider. Pattern
and content checks catch common credentials, not every possible secret: check what `--input` points at.

**Observability.** Every execution appends a line to `~/.skillos/traces.jsonl`:

```json
{"ts": "2026-12-31T01:14:29", "run_id": "20261231-011429-a13830", "skill": "architecture-analysis",
 "version": "1.0", "status": "success", "duration_ms": 4200, "input_tokens": 1200, "output_tokens": 850,
 "attempts": 1, "dependencies": ["codebase-exploration"], "provider": "anthropic", "model": "claude-opus-5-6", "errors": []}
```

---

## Evaluation

`eval/queries.yaml` contains 28 natural-language queries with graded relevance labels (2 = ideal
skill, 1 = also useful). Most are paraphrases that avoid the skills' own wording. Results from
`skillos eval` with the default model and weights:

| mode | Recall@3 | MRR | NDCG@3 | Hit@1 |
| --- | --- | --- | --- | --- |
| **hybrid** | **0.970** | **1.000** | **0.983** | **1.000** |
| semantic only | 0.935 | 0.964 | 0.930 | 0.929 |
| capability only | 0.869 | 0.929 | 0.877 | 0.893 |
| keyword only (BM25) | 0.815 | 0.876 | 0.816 | 0.821 |

Hybrid ranking does better than every individual signal. BM25 on its own fails on paraphrases
(`"this postgres report takes 30 seconds"`); embeddings on their own sometimes rank a broader skill
first.

Caveats: the set is small (28 queries, 11 skills), and the same set was used to diagnose a keyword
normalization bug and to confirm the default weights, so treat these numbers as optimistic. Add your
own queries with `skillos eval --file my-queries.yaml`.

---

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `SKILLOS_HOME` | `~/.skillos` | Library, traces and run reports |
| `SKILLOS_EMBEDDER` | `sentence-transformers` | Or `hashing` (fast, not semantic; for tests) |
| `SKILLOS_EMBED_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | Any sentence-transformers model; run `skillos reindex` after changing it |
| `SKILLOS_ALPHA` / `_BETA` / `_GAMMA` | `0.55` / `0.25` / `0.20` | Hybrid ranking weights |
| `SKILLOS_ANTHROPIC_MODEL` | `claude-opus-5-6` | Default Claude model (requests use adaptive thinking and `effort`, so pick a current model) |
| `SKILLOS_EFFORT` | `medium` | Claude effort level (`low` to `max`) |
| `SKILLOS_OPENAI_MODEL` | `gpt-4o` | Default OpenAI model |
| `SKILLOS_MIN_SCORE` | `0.15` | Goals whose best match scores lower are refused |

## Development

```bash
pip install -e ".[dev]"
pytest -q                 # 39 tests; offline, use the hashing embedder and fake providers
skillos eval -k 3         # retrieval quality with real embeddings
```

## Troubleshooting

| Message | What to do |
| --- | --- |
| `no Anthropic credentials found` | Run `ant auth login`, or set `ANTHROPIC_API_KEY` |
| `could not start the openai provider` | Set `OPENAI_API_KEY`, or use `--provider anthropic` |
| `In a non-interactive shell, pass --yes` | Add `--yes` in scripts and CI to confirm sending input to the LLM |
| `no skill matches this goal well enough` | Rephrase the goal, name skills with `skillos compose`, or add a skill |
| `required input '...' is not provided` | Supply it with `-p name=value`, or `--text` for the primary input |
| `index was built with ... run skillos reindex` | You changed `SKILLOS_EMBED_MODEL`; run `skillos reindex` |
| `skipped ... (possible secret)` | Intended. Copy the non-secret parts elsewhere if the skill needs them |
| Search ignores meaning (`semantic` is 0) | Run `skillos doctor`; check the model download and sqlite-vec |

## Roadmap

- Parallel execution of independent DAG branches
- LLM reranking of the top-k results
- Skill evaluation suites (golden inputs per skill) and a feedback loop from traces
- Proposing a new skill (`SKILL.md` draft, tests, approval) when no skill matches a goal
- MCP server so other agents can discover and run skills

## License

MIT
