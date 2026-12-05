"""tests/fixtures/olist_mini: reproducible from make_olist_mini.py, consistent, and carrying the known traps."""
from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

import pytest

from make_olist_mini import DEFAULT_OUT, write
from setup_db import OLIST_TABLES


def load(table: str) -> list[dict[str, str]]:
    fname, cols = OLIST_TABLES[table]
    with (DEFAULT_OUT / fname).open(newline="", encoding="utf-8-sig") as fh:
        r = csv.DictReader(fh)
        assert r.fieldnames == cols
        return list(r)


@pytest.fixture(scope="module")
def t():
    return {table: load(table) for table in OLIST_TABLES}


def test_committed_fixture_is_byte_identical_to_generator(tmp_path: Path):
    write(tmp_path)
    for fname, _ in OLIST_TABLES.values():
        assert (tmp_path / fname).read_bytes() == (DEFAULT_OUT / fname).read_bytes(), fname


def test_foreign_keys_hold(t):
    ids = {k: {r[col] for r in t[k]} for k, col in
           [("customers", "customer_id"), ("orders", "order_id"), ("products", "product_id"), ("sellers", "seller_id")]}
    assert {r["customer_id"] for r in t["orders"]} <= ids["customers"]
    for fact in ("order_items", "order_payments", "order_reviews"):
        assert {r["order_id"] for r in t[fact]} <= ids["orders"]
    assert {r["product_id"] for r in t["order_items"]} <= ids["products"]
    assert {r["seller_id"] for r in t["order_items"]} <= ids["sellers"]


def test_states_cover_both_rls_roles_and_an_uncovered_state(t):
    assert set(Counter(r["customer_state"] for r in t["customers"])) == {"SP", "RJ", "MG"}


def test_review_traps(t):
    by_review = Counter(r["review_id"] for r in t["order_reviews"])
    by_order = Counter(r["order_id"] for r in t["order_reviews"])
    assert any(n > 1 for n in by_review.values()), "a review_id shared by several orders"
    assert any(n > 1 for n in by_order.values()), "an order with several reviews"
    assert len({(r["review_id"], r["order_id"]) for r in t["order_reviews"]}) == len(t["order_reviews"])
    assert sum("\r\n" in r["review_comment_message"] for r in t["order_reviews"]) >= 2
    assert sum("\n" in r["review_comment_message"] and "\r" not in r["review_comment_message"]
               for r in t["order_reviews"]) >= 1


def test_geolocation_traps(t):
    zips = Counter(r["geolocation_zip_code_prefix"] for r in t["geolocation"])
    rows = Counter(tuple(r.values()) for r in t["geolocation"])
    assert any(n > 1 for n in zips.values()), "repeated zip prefixes"
    assert any(n > 1 for n in rows.values()), "exact duplicate rows"
    assert {r["customer_zip_code_prefix"] for r in t["customers"]} - set(zips), "customer zips missing from geo"


def test_category_traps(t):
    translated = {r["product_category_name"] for r in t["product_category_name_translation"]}
    cats = [r["product_category_name"] for r in t["products"]]
    assert "" in cats, "products with an empty category"
    assert {c for c in cats if c} - translated, "a category without translation"
    assert (DEFAULT_OUT / OLIST_TABLES["product_category_name_translation"][0]).read_bytes()[:3] == b"\xef\xbb\xbf"


def test_customer_unique_id_repeats_and_all_statuses_present(t):
    assert any(n > 1 for n in Counter(r["customer_unique_id"] for r in t["customers"]).values())
    assert len({r["order_status"] for r in t["orders"]}) == 8
