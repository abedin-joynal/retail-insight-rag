-- Applied by the database owner. The API never connects as this role.
CREATE TABLE IF NOT EXISTS tenants (
    id   integer PRIMARY KEY,
    name text NOT NULL
);

CREATE TABLE IF NOT EXISTS api_keys (
    key_hash  text PRIMARY KEY,               -- SHA-256; raw keys are never stored
    tenant_id integer NOT NULL REFERENCES tenants(id)
);

CREATE TABLE IF NOT EXISTS products (
    id             integer PRIMARY KEY,
    tenant_id      integer NOT NULL REFERENCES tenants(id),
    sku            text NOT NULL,
    name           text NOT NULL,
    name_bn        text NOT NULL,
    category       text NOT NULL,
    supplier       text NOT NULL,
    unit_price     numeric(10,2) NOT NULL CHECK (unit_price > 0),
    reorder_level  integer NOT NULL CHECK (reorder_level >= 0),
    lead_time_days integer NOT NULL CHECK (lead_time_days >= 0),
    UNIQUE (tenant_id, sku),
    UNIQUE (tenant_id, id)
);

CREATE TABLE IF NOT EXISTS stock (
    product_id integer PRIMARY KEY,
    tenant_id  integer NOT NULL,
    on_hand    integer NOT NULL CHECK (on_hand >= 0),
    FOREIGN KEY (tenant_id, product_id) REFERENCES products (tenant_id, id)
);

CREATE TABLE IF NOT EXISTS sales (
    id             bigint PRIMARY KEY,
    tenant_id      integer NOT NULL,
    product_id     integer NOT NULL,
    sold_on        date NOT NULL,
    quantity       integer NOT NULL CHECK (quantity > 0),
    unit_price     numeric(10,2) NOT NULL,
    payment_method text NOT NULL CHECK (payment_method IN ('cash', 'bkash', 'card')),
    FOREIGN KEY (tenant_id, product_id) REFERENCES products (tenant_id, id)
);
CREATE INDEX IF NOT EXISTS sales_tenant_date ON sales (tenant_id, sold_on);

-- "Days of stock left" is defined here once, so the model never has to derive it.
-- security_invoker makes the view obey the caller's row-level security.
CREATE OR REPLACE VIEW stock_cover WITH (security_invoker = true) AS
SELECT s.tenant_id,
       s.product_id,
       round(coalesce(u.units, 0) / 30.0, 2) AS avg_daily_units,
       round(s.on_hand / nullif(coalesce(u.units, 0) / 30.0, 0), 1) AS days_left
FROM stock s
LEFT JOIN (
    SELECT product_id, sum(quantity) AS units
    FROM sales
    WHERE sold_on > CURRENT_DATE - 30
    GROUP BY product_id
) u USING (product_id);

-- Row-level security: with no tenant set, nullif(...) is NULL and no row matches.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['products', 'stock', 'sales'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS tenant_only ON %I', t);
        EXECUTE format(
            'CREATE POLICY tenant_only ON %I FOR SELECT TO insight_reader
             USING (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::integer)', t);
    END LOOP;
END $$;

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO insight_reader, insight_auth;
GRANT SELECT ON products, stock, sales, stock_cover TO insight_reader;
GRANT SELECT ON api_keys, tenants TO insight_auth;

-- A SELECT could otherwise call set_config('app.tenant_id', ...) and switch tenant.
-- The API sets the tenant with SET LOCAL, which needs no function privilege.
REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC;
