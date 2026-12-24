"""Create the schema and deterministic synthetic data, then index the documents."""

import argparse
import random
from datetime import date, datetime, timedelta
from importlib.resources import files
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql

from insight.config import Settings
from insight.database import hash_key

DEMO_KEYS = {1: "demo-dhaka", 2: "demo-chittagong"}
TENANTS = {1: "Dhanmondi Daily Mart", 2: "Agrabad Super Shop"}

# name, Bangla name, category, supplier, price, daily demand, lead time
CATALOG = [
    ("Miniket Rice 5kg", "মিনিকেট চাল ৫ কেজি", "Grocery", "Padma Foods", 390, 6, 3),
    ("Soybean Oil 1L", "সয়াবিন তেল ১ লিটার", "Grocery", "Padma Foods", 185, 8, 3),
    ("Red Lentils 1kg", "মসুর ডাল ১ কেজি", "Grocery", "Padma Foods", 140, 5, 3),
    ("Sugar 1kg", "চিনি ১ কেজি", "Grocery", "Meghna Traders", 130, 5, 4),
    ("Salt 1kg", "লবণ ১ কেজি", "Grocery", "Meghna Traders", 42, 4, 4),
    ("Liquid Milk 1L", "তরল দুধ ১ লিটার", "Dairy", "Jamuna Dairy", 95, 9, 1),
    ("Yogurt 500g", "দই ৫০০ গ্রাম", "Dairy", "Jamuna Dairy", 110, 3, 1),
    ("Butter 200g", "মাখন ২০০ গ্রাম", "Dairy", "Jamuna Dairy", 230, 1, 2),
    ("Black Tea 400g", "চা পাতা ৪০০ গ্রাম", "Beverage", "Surma Tea", 220, 4, 5),
    ("Mango Juice 1L", "আমের জুস ১ লিটার", "Beverage", "Meghna Traders", 120, 4, 4),
    ("Drinking Water 2L", "খাবার পানি ২ লিটার", "Beverage", "Meghna Traders", 35, 10, 2),
    ("Potato Chips", "আলুর চিপস", "Snacks", "Karnaphuli Snacks", 25, 9, 3),
    ("Biscuits", "বিস্কুট", "Snacks", "Karnaphuli Snacks", 40, 8, 3),
    ("Chanachur 300g", "চানাচুর ৩০০ গ্রাম", "Snacks", "Karnaphuli Snacks", 85, 4, 3),
    ("Bath Soap", "গোসলের সাবান", "Household", "Teesta Care", 65, 5, 6),
    ("Detergent 1kg", "ডিটারজেন্ট ১ কেজি", "Household", "Teesta Care", 160, 3, 6),
    ("Toothpaste", "টুথপেস্ট", "Household", "Teesta Care", 120, 3, 6),
    ("Dishwashing Liquid", "বাসন ধোয়ার তরল", "Household", "Teesta Care", 105, 2, 6),
]
HISTORY_DAYS = 120


def _packaged(path: str) -> str:
    return files("insight").joinpath(path).read_text(encoding="utf-8")


def create_schema(conn: psycopg.Connection, reader_password: str, auth_password: str) -> None:
    for role, password in (("insight_reader", reader_password), ("insight_auth", auth_password)):
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
        verb = sql.SQL("ALTER" if exists else "CREATE")
        conn.execute(
            sql.SQL("{} ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}").format(
                verb, sql.Identifier(role), sql.Literal(password)
            )
        )
    conn.execute(_packaged("db/schema.sql").encode())


def seed_data(conn: psycopg.Connection, today: date) -> None:
    conn.execute("TRUNCATE sales, stock, products, api_keys, tenants")
    products: list[tuple[Any, ...]] = []
    stock: list[tuple[Any, ...]] = []
    sales: list[tuple[Any, ...]] = []
    for tenant_id, scale in ((1, 1.0), (2, 0.6)):
        rng = random.Random(tenant_id)  # noqa: S311 - reproducible demo data, not security
        for i, (name, bn, category, supplier, price, demand, lead) in enumerate(CATALOG, 1):
            pid = tenant_id * 100 + i
            daily = demand * scale
            tenant_price = price if tenant_id == 1 else round(price * 1.05)
            reorder = max(5, round(daily * (lead + 4)))
            sku = f"SKU-{i:03}"
            products.append(
                (pid, tenant_id, sku, name, bn, category, supplier, tenant_price, reorder, lead)
            )
            # Every third product is short, so low-stock questions have answers.
            on_hand = round(daily * rng.uniform(0, 5)) if i % 3 == 0 else round(daily * 25)
            stock.append((pid, tenant_id, on_hand))
            for ago in range(HISTORY_DAYS):
                day = today - timedelta(days=ago)
                weekend = 1.4 if day.weekday() in (4, 5) else 1.0  # Friday and Saturday
                left = max(0, round(rng.gauss(daily * weekend, daily * 0.35)))
                while left:
                    qty = min(left, rng.randint(1, 4))
                    left -= qty
                    pay = rng.choices(("cash", "bkash", "card"), (55, 35, 10))[0]
                    sales.append((len(sales) + 1, tenant_id, pid, day, qty, tenant_price, pay))
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO tenants VALUES (%s, %s)", list(TENANTS.items()))
        cur.executemany(
            "INSERT INTO api_keys VALUES (%s, %s)", [(hash_key(k), t) for t, k in DEMO_KEYS.items()]
        )
        for table, rows in (("products", products), ("stock", stock), ("sales", sales)):
            with cur.copy(sql.SQL("COPY {} FROM STDIN").format(sql.Identifier(table))) as copy:
                for row in rows:
                    copy.write_row(row)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true", help="replace existing demo data")
    args = parser.parse_args()
    settings = Settings()  # type: ignore[call-arg]
    today = datetime.now(ZoneInfo(settings.timezone)).date()
    with psycopg.connect(settings.owner_database_url.get_secret_value()) as conn:
        create_schema(
            conn,
            settings.reader_password.get_secret_value(),
            settings.auth_password.get_secret_value(),
        )
        empty = conn.execute("SELECT 1 FROM tenants LIMIT 1").fetchone() is None
        if empty or args.reset:
            seed_data(conn, today)
            print(f"Seeded {len(TENANTS)} demo shops with sales up to {today}.")
        else:
            print("Data already present; use --reset to replace it.")

    from insight.documents_index import DocumentIndex, build_embeddings

    index = DocumentIndex(settings.chroma_dir, build_embeddings(settings))
    print(f"Indexed {index.rebuild(list(TENANTS))} document sections.")


if __name__ == "__main__":
    main()
