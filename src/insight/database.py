"""Read-only, tenant-scoped query execution."""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from psycopg import sql
from psycopg_pool import ConnectionPool


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: Sequence[Sequence[Any]]
    truncated: bool


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def tenant_for_key(pool: ConnectionPool, raw_key: str) -> int | None:
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT tenant_id FROM api_keys WHERE key_hash = %s", (hash_key(raw_key),)
        ).fetchone()
    return int(row[0]) if row else None


def run_query(
    pool: ConnectionPool,
    tenant_id: int,
    query: str,
    *,
    timezone: str,
    timeout_ms: int,
    max_rows: int,
) -> QueryResult:
    """Run one SELECT as the reader role; PostgreSQL enforces the tenant."""
    with pool.connection() as conn, conn.transaction(force_rollback=True):
        conn.execute("SET TRANSACTION READ ONLY")
        for name, value in (
            ("app.tenant_id", str(int(tenant_id))),
            ("statement_timeout", str(int(timeout_ms))),
            ("timezone", timezone),
        ):
            conn.execute(
                sql.SQL("SET LOCAL {} = {}").format(
                    sql.SQL(".").join(map(sql.Identifier, name.split("."))), sql.Literal(value)
                )
            )
        # prepare=True uses the extended protocol, which accepts only one statement.
        cur = conn.execute(query.encode(), prepare=True)
        rows = cur.fetchmany(max_rows + 1)
        columns = [c.name for c in cur.description or []]
    return QueryResult(columns, rows[:max_rows], len(rows) > max_rows)
