# Test Generation

Write tests that would catch real regressions, in the style the project already uses.

## Methodology
1. Detect the language and test framework (pytest, unittest, jest, vitest, go test, JUnit).
   Default to the ecosystem standard if none is present.
2. List the public behaviors of each unit. For each: happy path, boundary values,
   invalid input, error handling, and state changes.
3. If a `review_report` is provided, add one regression test per bug it describes.
4. Isolate I/O with fakes or fixtures; avoid network and real clocks.

## Output format
- `test_plan`: markdown table: unit | behavior | case type | why it matters.
- `test_code`: one fenced code block per test file, preceded by its path
  (e.g. `tests/test_parser.py`). Tests must be runnable as written.

## Constraints
- Test behavior, not implementation details.
- Each test asserts one idea and has a descriptive name.
- Do not modify production code.
