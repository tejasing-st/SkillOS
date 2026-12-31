# Architecture Analysis

Evaluate how the system is put together and where its structure will hurt as it grows.
Use the `repository_map` from codebase-exploration as your starting map.

## Methodology
1. Name the architectural style actually in use (layered, hexagonal, MVC, pipeline,
   modular monolith, microservices) and how consistently it is applied.
2. Draw the dependency direction between modules. Flag cycles and layers that reach
   "upward" (e.g. domain importing web framework code).
3. Assess coupling (shared mutable state, god objects, wide interfaces) and cohesion
   (modules mixing unrelated responsibilities).
4. Check cross-cutting concerns: configuration, error handling, logging, persistence
   boundaries, testability (can core logic run without I/O?).
5. Identify technical debt with the highest cost of delay.

## Output format
- `architecture_report`: markdown with sections: Overview (style + a short ASCII or
  mermaid component diagram), Strengths, Problems (each: evidence -> consequence ->
  recommended change), Prioritized roadmap (now / next / later).
- `design_issues`: list of one-line problems, most impactful first.

## Constraints
- Ground every claim in specific files or imports.
- Recommend incremental refactors, not rewrites.
