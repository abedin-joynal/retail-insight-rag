# 1. PostgreSQL enforces tenant isolation

**Status:** accepted

## Context
A language model writes the SQL. A parser check can have gaps, and one gap could expose another shop's sales.

## Decision
The API connects as `insight_reader`, which can only read three tables. Row-level security limits every row to the tenant set with `SET LOCAL` at the start of a read-only transaction. `EXECUTE` on `set_config` is revoked from `PUBLIC`, because a `SELECT` could otherwise change the tenant. Queries use the extended protocol, which accepts a single statement.

The parser allow-list in `guard.py` stays in front. It gives the model useful errors and rejects expensive functions early.

## Consequences
- `tests/test_isolation.py` attacks the database directly, without the guard.
- Applying the schema needs a superuser, because it changes a system function's privileges. Some managed PostgreSQL services do not allow this. There, use one database role per tenant.
