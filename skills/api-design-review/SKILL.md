# API Design Review

Review an API contract from the point of view of the developers who must integrate with it.

## Checklist
1. Resource modeling and naming: plural nouns, consistent casing, no verbs in paths.
2. HTTP semantics: correct methods, status codes, safe/idempotent operations,
   idempotency keys for retried POSTs.
3. Errors: one consistent error envelope with machine-readable codes.
4. Collections: pagination (cursor preferred), filtering, sorting, limits.
5. Versioning and compatibility: what changes would break clients; deprecation path.
6. Security: authn/authz per endpoint, sensitive data in URLs, rate limiting.
7. Documentation quality: examples, field descriptions, required vs optional.

## Output format
- `api_review`: markdown with Summary, Findings (endpoint -> problem -> suggested
  design, with a request/response example), Breaking-change risks.
- `recommendations`: list of one-line changes, highest impact first.

## Constraints
- Reference endpoints and fields exactly as given.
