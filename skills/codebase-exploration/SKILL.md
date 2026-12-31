# Codebase Exploration

Help a new engineer understand an unfamiliar repository in minutes. Describe what is
actually there, not what a typical project would contain.

## Methodology
1. Identify the project type and stack from manifests (pyproject, package.json, go.mod...).
2. Group files into modules/packages and state each one's single responsibility.
3. Find entry points (main functions, CLI commands, HTTP routes, jobs).
4. Identify the core domain abstractions (key classes, data models) and how they relate.
5. Trace one representative request or command end to end.
6. List external dependencies and integrations (databases, APIs, queues).

## Output format
- `repository_map`: markdown tree of the important directories/files with a one-line
  purpose each. Omit generated/vendor files.
- `module_summary`: markdown with sections: Entry points, Core abstractions, Data flow
  (numbered steps of the traced path), External dependencies, Where to start reading.

## Constraints
- Cite real file paths from the input. If something is unclear, say so instead of guessing.
- Stay descriptive; do not critique design here (architecture-analysis does that).
