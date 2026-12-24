import pytest

from insight.guard import UnsafeSQL, check_sql


@pytest.mark.parametrize(
    "query",
    [
        "SELECT name FROM products",
        "SELECT SUM(quantity * unit_price) FROM sales WHERE sold_on > CURRENT_DATE - 7",
        "SELECT date_trunc('month', sold_on), COUNT(*) FROM sales GROUP BY 1",
        "WITH s AS (SELECT product_id, SUM(quantity) q FROM sales GROUP BY 1) "
        "SELECT p.name, s.q FROM s JOIN products p ON p.id = s.product_id",
        "SELECT name FROM products UNION SELECT category FROM products",
        "SELECT name FROM products WHERE EXISTS "
        "(SELECT 1 FROM stock WHERE product_id = products.id AND on_hand > 0)",
        "SELECT EXTRACT(DOW FROM sold_on), to_char(sold_on, 'Day') FROM sales",
        "SELECT name, CASE WHEN unit_price > 100 THEN 'high' ELSE 'low' END FROM products",
    ],
)
def test_allows_reporting_queries(query):
    assert check_sql(query)


@pytest.mark.parametrize(
    "query",
    [
        "",
        "not sql at all (",
        "DELETE FROM sales",
        "UPDATE stock SET on_hand = 0",
        "DROP TABLE sales",
        "SELECT 1; DROP TABLE sales",
        "WITH d AS (DELETE FROM sales RETURNING *) SELECT * FROM d",
        "SELECT * INTO copied FROM sales",
        "SELECT * FROM stock FOR UPDATE",
        "SELECT * FROM api_keys",
        "SELECT * FROM pg_catalog.pg_user",
        "SELECT * FROM public.sales",
        "SELECT * FROM pg_settings",
        "SELECT (SELECT key_hash FROM api_keys LIMIT 1) FROM products",
        "WITH api_keys AS (SELECT * FROM api_keys) SELECT * FROM api_keys",
        "SELECT set_config('app.tenant_id', '2', true)",
        "SELECT current_setting('app.tenant_id')",
        "SELECT pg_sleep(10)",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT * FROM generate_series(1, 1000000000)",
        "SELECT repeat('x', 1000000000)",
        "WITH RECURSIVE r AS (SELECT 1 n UNION ALL SELECT n + 1 FROM r) SELECT * FROM r",
        "COPY sales TO '/tmp/x'",
        "SET app.tenant_id = '2'",
        "EXPLAIN SELECT * FROM sales",
    ],
)
def test_rejects_everything_else(query):
    with pytest.raises(UnsafeSQL):
        check_sql(query)
