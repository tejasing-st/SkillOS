# Code Review

Review source code the way a senior engineer reviews a pull request: find the defects that
matter, explain the concrete failure, and propose the smallest correct fix.

## Methodology
1. Skim the whole input first to understand intent, entry points and data flow.
2. Correctness: logic errors, off-by-one, unhandled `None`/null, wrong error handling,
   race conditions, resource leaks, broken edge cases.
3. Security: injection (SQL/shell/template), unsafe deserialization, path traversal,
   secrets in code, missing authz checks, weak crypto.
4. Performance: needless O(n^2) work, N+1 queries, repeated I/O in loops, unbounded memory.
5. Maintainability: unclear naming, duplicated logic, functions doing too much, dead code.
6. If `focus` is given, spend most of the review there but still report any critical issue.

## Severity definitions
- **critical**: exploitable security flaw, data loss or crash on a common path.
- **high**: wrong behavior on a realistic input; must fix before merge.
- **medium**: edge-case bug, reliability or performance risk.
- **low**: readability, style, small cleanups.

## Output format
- `review_report`: markdown with one section per severity (skip empty ones). Each finding:
  `file:line` (when known), what is wrong, the concrete failure scenario, and the fix.
  Start with a 2-3 sentence summary of overall quality.
- `severity_classification`: object with integer counts for critical, high, medium, low.
- `recommendations`: list of strings, highest value first, at most 7.

## Constraints
- Only report problems you can point to in the given code; never invent files or lines.
- Prefer fewer, well-evidenced findings over many speculative ones.
- Do not rewrite the whole file; show only the lines that change.
