"""Stage 0: the Olist load is complete and consistent.

Expected row counts are computed from the CSV files at test time (csv records, not text
lines: review comments contain newlines). Nothing is hard-coded.
Counts are read as agent_hq, whose RLS policy sees every row.
"""
from __future__ import annotations

import csv
import sys
from functools import lru_cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from setup_db import OLIST_TABLES, data_dir  # noqa: E402

RAW = data_dir()  # $DATA_AGENT_DATA_DIR: must be the directory the database was loaded from
pytestmark = pytest.mark.integration

PRIMARY_KEYS = {
    "customers": ["customer_id"],
    "geolocation": ["geolocation_id"],
    "orders": ["order_id"],
    "order_items": ["order_id", "order_item_id"],
    "order_payments": ["order_id", "payment_sequential"],
    "order_reviews": ["review_id", "order_id"],
    "products": ["product_id"],
    "sellers": ["seller_id"],
    "product_category_name_translation": ["product_category_name"],
}
FACT_TABLES = ["order_items", "order_payments", "order_reviews"]


@lru_cache(maxsize=None)
def csv_records(fname: str) -> int:
    path = RAW / fname
    if not path.exists():
        pytest.skip(f"{path} not present")
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        next(reader)
        return sum(1 for _ in reader)


def scalar(conn, query: str):
    with conn.cursor() as cur:
        cur.execute(query)
        return cur.fetchone()[0]


@pytest.mark.parametrize("table", list(OLIST_TABLES))
def test_row_count_matches_csv(hq_conn, table):
    fname, _ = OLIST_TABLES[table]
    assert scalar(hq_conn, f"SELECT count(*) FROM olist.{table}") == csv_records(fname)


@pytest.mark.parametrize("table", list(PRIMARY_KEYS))
def test_primary_key_declared_and_unique(hq_conn, table):
    with hq_conn.cursor() as cur:
        cur.execute(
            """SELECT array_agg(a.attname ORDER BY k.ord)
                 FROM pg_constraint c
                 CROSS JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord)
                 JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
                WHERE c.contype = 'p' AND c.conrelid = %s::regclass""",
            (f"olist.{table}",),
        )
        assert cur.fetchone()[0] == PRIMARY_KEYS[table]
    cols = ", ".join(PRIMARY_KEYS[table])
    total = scalar(hq_conn, f"SELECT count(*) FROM olist.{table}")
    distinct = scalar(hq_conn, f"SELECT count(*) FROM (SELECT DISTINCT {cols} FROM olist.{table}) d")
    assert total == distinct


def test_orders_customer_state_matches_customers(hq_conn):
    assert scalar(hq_conn, """
        SELECT count(*) FROM olist.orders o JOIN olist.customers c USING (customer_id)
         WHERE o.customer_state IS DISTINCT FROM c.customer_state""") == 0


@pytest.mark.parametrize("table", FACT_TABLES)
def test_fact_customer_state_matches_orders(hq_conn, table):
    assert scalar(hq_conn, f"""
        SELECT count(*) FROM olist.{table} t JOIN olist.orders o USING (order_id)
         WHERE t.customer_state IS DISTINCT FROM o.customer_state""") == 0
    assert scalar(hq_conn, f"SELECT count(*) FROM olist.{table} WHERE customer_state IS NULL") == 0


def test_foreign_keys_present(hq_conn):
    with hq_conn.cursor() as cur:
        cur.execute("""SELECT conname FROM pg_constraint
                        WHERE contype = 'f' AND connamespace = 'olist'::regnamespace
                        ORDER BY conname""")
        names = [r[0] for r in cur.fetchall()]
    assert names == sorted([
        "orders_customer_fk", "items_order_fk", "items_product_fk",
        "items_seller_fk", "payments_order_fk", "reviews_order_fk"])


def test_database_encoding_and_collation(hq_conn):
    with hq_conn.cursor() as cur:
        cur.execute("""SELECT pg_encoding_to_char(encoding), datcollate
                         FROM pg_database WHERE datname = 'olist'""")
        assert cur.fetchone() == ("UTF8", "C")


def test_multiline_review_text_survived(hq_conn):
    """Reviews contain quoted newlines; COPY CSV must keep them inside one field."""
    path = RAW / OLIST_TABLES["order_reviews"][0]
    if not path.exists():
        pytest.skip("reviews CSV not present")
    with path.open(newline="", encoding="utf-8-sig") as fh:
        expected = sum(1 for row in csv.DictReader(fh)
                       if "\n" in row["review_comment_message"] or "\r" in row["review_comment_message"]
                       or "\n" in row["review_comment_title"] or "\r" in row["review_comment_title"])
    got = scalar(hq_conn, r"""
        SELECT count(*) FROM olist.order_reviews
         WHERE review_comment_message ~ '[\r\n]' OR review_comment_title ~ '[\r\n]'""")
    assert got == expected
