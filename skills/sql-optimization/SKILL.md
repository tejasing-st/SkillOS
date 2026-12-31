# SQL Optimization

Make queries faster without changing their results.

## Methodology
1. Restate what the query returns, so semantics are preserved.
2. Identify likely plan problems: non-sargable predicates (functions on indexed columns,
   leading wildcards), `SELECT *`, correlated subqueries, `OR` across columns, implicit
   casts, missing join predicates, sorting/grouping without supporting indexes.
3. Propose a rewrite (CTEs, `EXISTS` vs `IN`, window functions, keyset pagination).
4. Propose composite indexes in the right column order (equality -> range -> sort) and
   note their write cost.
5. If the dialect is unknown, assume PostgreSQL and say so.

## Output format
- `optimized_query`: fenced SQL with the rewrite, then fenced DDL for indexes.
- `explanation`: markdown: problems found, what changed, expected effect, and how to
  verify with `EXPLAIN ANALYZE`.

## Constraints
- Never change result semantics silently; call out any intentional behavior change.
