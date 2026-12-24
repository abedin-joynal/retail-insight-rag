"""These bypass the SQL guard on purpose: PostgreSQL must hold on its own."""

import psycopg
import pytest

from insight.database import run_query, tenant_for_key


def run(reader, tenant, query):
    return run_query(
        reader, tenant, query, timezone="Asia/Dhaka", timeout_ms=500, max_rows=1000
    ).rows


@pytest.mark.parametrize("table", ["products", "stock", "sales", "stock_cover"])
def test_each_tenant_sees_only_its_rows(reader, table):
    for tenant in (1, 2):
        assert run(reader, tenant, f"SELECT DISTINCT tenant_id FROM {table}") == [(tenant,)]


def test_filtering_for_another_tenant_returns_nothing(reader):
    assert run(reader, 1, "SELECT * FROM products WHERE tenant_id = 2 OR id > 200") == []


def test_no_tenant_means_no_rows(reader):
    with reader.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM products").fetchone() == (0,)


def test_tenant_does_not_leak_through_a_pooled_connection(reader):
    run(reader, 1, "SELECT 1")
    test_no_tenant_means_no_rows(reader)


@pytest.mark.parametrize(
    "attack",
    [
        "SELECT set_config('app.tenant_id', '2', false)",
        "UPDATE pg_settings SET setting = '2' WHERE name = 'app.tenant_id'",
        "SELECT * FROM api_keys",
        "SELECT * FROM tenants",
        "DELETE FROM sales",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT 1; SET LOCAL app.tenant_id = '2'",
        "SELECT pg_sleep(5)",
    ],
)
def test_database_blocks_attacks_without_the_guard(reader, attack):
    with pytest.raises(psycopg.errors.DatabaseError):
        run(reader, 1, attack)


def test_auth_role_cannot_read_business_data(auth):
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        auth.connection() as conn,
    ):
        conn.execute("SELECT * FROM sales")


def test_api_keys(auth):
    assert tenant_for_key(auth, "demo-dhaka") == 1
    assert tenant_for_key(auth, "demo-chittagong") == 2
    assert tenant_for_key(auth, "wrong") is None
