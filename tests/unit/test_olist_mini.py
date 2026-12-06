"""tests/fixtures/olist_mini: reproducible from make_olist_mini.py, consistent, and carrying the known traps.

Trap invariants: every real-data feature a golden trap depends on (docs/data_notes.md) must also hold in the
mini fixture, and strongly enough that the trap's naive SQL gives a different answer than the gold SQL.
"Exists somewhere in the table" is not enough: a shared review_id with differing scores existed before, yet
the g09 naive SQL scored right on it (L39). Each invariant names the golden items it serves; TRAP_INVARIANTS
must cover every trap item in eval/olist_golden.yaml.
"""
from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

import pytest
import yaml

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


TRAP_INVARIANTS: dict[str, set[str]] = {}  # invariant test name -> golden trap items it serves


def serves(*items: str):
    def mark(fn):
        TRAP_INVARIANTS[fn.__name__] = set(items)
        return fn
    return mark


def ordered_customers(t) -> list[dict[str, str]]:
    ordered = {r["customer_id"] for r in t["orders"]}
    return [c for c in t["customers"] if c["customer_id"] in ordered]


# ---- data_notes 1: order_reviews.review_id is not unique ------------------------------------------------
@serves("trap_review_count_grain")
def test_inv_order_with_several_reviews(t):
    """Real: 551 extra rows from orders with several reviews. count(*) > count(DISTINCT order_id)."""
    by_order = Counter(r["order_id"] for r in t["order_reviews"])
    assert len(by_order) < len(t["order_reviews"])


@serves("g09_review_score_distribution")
def test_inv_shared_review_id_rows_are_copies(t):
    """Real: 789 review_ids span several orders, and all 789 carry identical score / text / dates.
    So DISTINCT (review_id, score) removes rows; with differing scores it would remove none."""
    rows: dict[str, list[dict[str, str]]] = {}
    for r in t["order_reviews"]:
        rows.setdefault(r["review_id"], []).append(r)
    shared = {k: v for k, v in rows.items() if len({r["order_id"] for r in v}) > 1}
    assert shared, "a review_id shared by several orders"
    payload = lambda r: {k: v for k, v in r.items() if k != "order_id"}
    for k, v in shared.items():
        assert all(payload(r) == payload(v[0]) for r in v), f"shared review_id {k} rows differ beyond order_id"
    assert len({(r["review_id"], r["review_score"]) for r in t["order_reviews"]}) < len(t["order_reviews"])


def test_review_primary_key_and_multiline_comments(t):
    """Import, not a trap: PK (review_id, order_id); comments with CR/LF inside quoted fields."""
    assert len({(r["review_id"], r["order_id"]) for r in t["order_reviews"]}) == len(t["order_reviews"])
    assert sum("\r\n" in r["review_comment_message"] for r in t["order_reviews"]) >= 2
    assert sum("\n" in r["review_comment_message"] and "\r" not in r["review_comment_message"]
               for r in t["order_reviews"]) >= 1


# ---- data_notes 2: geolocation zip prefix is not unique ----------------------------------------------
@serves("trap_geo_zip_fanout")
def test_inv_zip_prefix_one_to_many_reaches_orders(t):
    """Real: up to 1,146 rows per prefix; joining directly turns 99,441 orders into 15M rows.
    Needs a customer WITH an order whose zip has several geo rows, not only some repeated zip."""
    zips = Counter(r["geolocation_zip_code_prefix"] for r in t["geolocation"])
    rows = Counter(tuple(r.values()) for r in t["geolocation"])
    assert any(n > 1 for n in rows.values()), "exact duplicate rows"
    assert any(zips[c["customer_zip_code_prefix"]] > 1 for c in ordered_customers(t))


@serves("trap_geo_zip_fanout")
def test_inv_ordered_customer_zip_missing_from_geolocation(t):
    """Real: 278 customers' zips are not in geolocation. Their orders count only with a LEFT JOIN."""
    zips = {r["geolocation_zip_code_prefix"] for r in t["geolocation"]}
    assert any(c["customer_zip_code_prefix"] not in zips for c in ordered_customers(t))


# ---- data_notes 3: category translation is incomplete -------------------------------------------------
@serves("trap_category_translation_left_join", "g03_top10_categories_by_orders")
def test_inv_sold_products_without_translation_or_category(t):
    """Real: 13 products in untranslated categories, 610 with no category; 1,627 order item rows affected.
    Both kinds must be SOLD (in order_items), else an inner join to the translation table loses nothing."""
    translated = {r["product_category_name"] for r in t["product_category_name_translation"]}
    cat = {p["product_id"]: p["product_category_name"] for p in t["products"]}
    sold = [cat[i["product_id"]] for i in t["order_items"]]
    assert "" in sold, "a sold product with no category"
    assert any(c and c not in translated for c in sold), "a sold product in an untranslated category"
    assert (DEFAULT_OUT / OLIST_TABLES["product_category_name_translation"][0]).read_bytes()[:3] == b"\xef\xbb\xbf"


# ---- data_notes 4: grains of order_items and customers -------------------------------------------------
@serves("g03_top10_categories_by_orders")
def test_inv_order_with_several_units_of_one_product(t):
    """Real: an order lists one row per unit. count(*) over items overstates orders per category."""
    assert any(n > 1 for n in Counter((i["order_id"], i["product_id"]) for i in t["order_items"]).values())


@serves("g14_repeat_customers")
def test_inv_one_person_several_customer_ids_with_orders(t):
    """Real: customer_id is new for every order (99,441 = 99,441). A repeat buyer shows only through
    customer_unique_id, so some unique_id must have >= 2 ORDERS while no customer_id has 2."""
    owner = {c["customer_id"]: c["customer_unique_id"] for c in t["customers"]}
    per_customer = Counter(o["customer_id"] for o in t["orders"])
    per_person = Counter(owner[o["customer_id"]] for o in t["orders"])
    assert max(per_customer.values()) == 1
    assert any(n >= 2 for n in per_person.values())


def test_all_statuses_present(t):
    assert len({r["order_status"] for r in t["orders"]}) == 8


def test_every_golden_trap_has_an_invariant():
    golden = yaml.safe_load((DEFAULT_OUT.parents[2] / "eval" / "olist_golden.yaml").read_text(encoding="utf-8"))
    traps = {it["id"] for it in golden["items"] if it.get("trap")}
    covered = set().union(*TRAP_INVARIANTS.values())
    assert traps == covered, (traps - covered, covered - traps)
