"""Generate tests/fixtures/olist_mini: a small, fully synthetic dataset with the Olist file layout.

No row is copied from the Olist data (CC BY-NC-SA); every id, name and value is produced here
from a fixed seed, so the output is byte-for-byte reproducible and can be committed under MIT.

It reproduces the traps documented in docs/data_notes.md so the CI exercises them:
  * one review_id shared by several orders, same content (review PK is (review_id, order_id))
  * orders with more than one review                    (count DISTINCT order_id vs rows)
  * repeated zip prefixes in geolocation, incl. exact duplicate rows (geo fan-out)
  * customer zip prefixes missing from geolocation
  * review comments with embedded CR/LF inside quoted fields
  * a category with no English translation, and products with an empty category
  * one customer_unique_id behind several customer_ids
  * a UTF-8 BOM on the translation file, like the upstream file
States: SP, RJ, MG customers (RLS roles sp/rj plus an uncovered state); sellers also in PR.

    python scripts/make_olist_mini.py [--out tests/fixtures/olist_mini]
"""
from __future__ import annotations

import argparse
import csv
import io
import random
from datetime import datetime, timedelta
from pathlib import Path

from setup_db import OLIST_TABLES

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "tests" / "fixtures" / "olist_mini"
SEED = 20261206

N_CUSTOMERS = {"SP": 150, "RJ": 90, "MG": 60}
N_SELLERS = {"SP": 20, "RJ": 8, "MG": 8, "PR": 4}
N_PRODUCTS = 80
CITIES = {"SP": ["são paulo", "campinas", "santos"], "RJ": ["rio de janeiro", "niteroi"],
          "MG": ["belo horizonte", "uberlandia"], "PR": ["curitiba"]}
ZIP_RANGE = {"SP": (1000, 19999), "RJ": (20000, 28999), "MG": (30000, 39999), "PR": (80000, 87999)}
CATEGORIES = {"beleza_saude": "health_beauty", "informatica_acessorios": "computers_accessories",
              "cama_mesa_banho": "bed_bath_table", "esporte_lazer": "sports_leisure",
              "moveis_decoracao": "furniture_decor", "brinquedos": "toys", "relogios_presentes": "watches_gifts"}
UNTRANSLATED = "pc_gamer"
STATUSES = (["delivered"] * 80 + ["shipped"] * 5 + ["canceled"] * 4 + ["unavailable"] * 3 +
            ["invoiced"] * 3 + ["processing"] * 3 + ["created", "approved"])
PAYMENT_TYPES = ["credit_card"] * 7 + ["boleto"] * 2 + ["debit_card"]
COMMENTS = ["produto chegou antes do prazo", "gostei muito", "não recebi o produto",
            "veio com defeito", "recomendo", "entrega atrasou"]
MULTILINE = ["chegou rapido.\r\nrecomendo", "embalagem ruim\nmas produto ok", "linha 1\r\nlinha 2\r\nlinha 3",
             "otimo\n\nvoltarei a comprar"]
T0 = datetime(2017, 1, 1)


class Gen:
    def __init__(self, seed: int = SEED):
        self.r = random.Random(seed)

    def hexid(self) -> str:
        return f"{self.r.getrandbits(128):032x}"

    def ts(self, base: datetime, lo_h: float, hi_h: float) -> datetime:
        return base + timedelta(seconds=int(self.r.uniform(lo_h, hi_h) * 3600))

    def zip_(self, state: str) -> str:
        lo, hi = ZIP_RANGE[state]
        return f"{self.r.randint(lo, hi):05d}"


def fmt(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, float):
        return f"{v:.2f}"
    return str(v)


def build() -> dict[str, list[list[object]]]:
    g = Gen()
    rows: dict[str, list[list[object]]] = {t: [] for t in OLIST_TABLES}

    # customers: one customer_id per order (as upstream); a few unique_ids repeat
    customers = []
    for state, n in N_CUSTOMERS.items():
        for _ in range(n):
            customers.append((g.hexid(), g.hexid(), g.zip_(state), g.r.choice(CITIES[state]), state))
    for i in range(1, 6):  # same person, several customer_ids
        c = customers[i * 7]
        customers[i * 7 + 1] = (customers[i * 7 + 1][0], c[1], *customers[i * 7 + 1][2:])
    rows["customers"] = [list(c) for c in customers]

    sellers = [(g.hexid(), g.zip_(st), g.r.choice(CITIES[st]), st) for st, n in N_SELLERS.items() for _ in range(n)]
    rows["sellers"] = [list(s) for s in sellers]

    # geolocation: 1-4 rows per zip, some exact duplicates; skip 6 customer zips entirely
    missing = {customers[i][2] for i in range(0, 300, 50)}
    zips = sorted({(c[2], c[3], c[4]) for c in customers} | {(s[1], s[2], s[3]) for s in sellers})
    for z, city, st in zips:
        if z in missing:
            continue
        lat, lng = round(g.r.uniform(-25, -15), 6), round(g.r.uniform(-50, -40), 6)
        for k in range(g.r.choice([1, 1, 2, 3, 4])):
            jitter = 0 if k <= 1 else round(g.r.uniform(-0.01, 0.01), 6)  # rows 0 and 1 are identical
            rows["geolocation"].append([z, repr(lat + jitter), repr(lng + jitter), city, st])

    cats = list(CATEGORIES) + [UNTRANSLATED]
    products = []
    for i in range(N_PRODUCTS):
        cat = "" if i % 27 == 5 else cats[i % len(cats)]
        dims = [g.r.randint(10, 60), g.r.randint(50, 2000), g.r.randint(1, 5), g.r.randint(100, 9000),
                g.r.randint(10, 60), g.r.randint(2, 40), g.r.randint(10, 50)]
        products.append([g.hexid(), cat, *([None] * 3 if cat == "" else dims[:3]), *dims[3:]])
    rows["products"] = products
    rows["product_category_name_translation"] = [[k, v] for k, v in CATEGORIES.items()]

    orders = []
    for c in customers:
        oid, status = g.hexid(), g.r.choice(STATUSES)
        bought = T0 + timedelta(seconds=g.r.randint(0, 600 * 24 * 3600))
        approved = None if status == "created" else g.ts(bought, 0.1, 30)
        carrier = g.ts(approved, 24, 120) if status in {"delivered", "shipped"} else None
        delivered = g.ts(carrier, 48, 600) if status == "delivered" else None
        estimated = (bought + timedelta(days=g.r.randint(10, 40))).replace(hour=0, minute=0, second=0)
        orders.append([oid, c[0], status, bought, approved, carrier, delivered, estimated])
    rows["orders"] = orders

    for o in orders:
        oid, status, bought = o[0], o[2], o[3]
        if status in {"unavailable", "created"}:
            continue  # upstream: some orders have no items
        p = g.r.choice(products)
        s = g.r.choice(sellers)
        total = 0.0
        for item_no in range(1, g.r.choice([1, 1, 1, 2, 3]) + 1):  # same product repeated per unit
            price, freight = round(g.r.uniform(9.9, 499.9), 2), round(g.r.uniform(5, 60), 2)
            total += price + freight
            rows["order_items"].append([oid, item_no, p[0], s[0], g.ts(bought, 24, 168), price, freight])
        if g.r.random() < 0.1:
            voucher = round(min(total - 1, g.r.uniform(5, 40)), 2)
            rows["order_payments"].append([oid, 1, "voucher", 1, voucher])
            rows["order_payments"].append([oid, 2, "credit_card", g.r.randint(1, 10), round(total - voucher, 2)])
        else:
            ptype = g.r.choice(PAYMENT_TYPES)
            inst = g.r.randint(1, 10) if ptype == "credit_card" else 1
            rows["order_payments"].append([oid, 1, ptype, inst, round(total, 2)])

    reviewed = [o for o in orders if o[2] in {"delivered", "canceled", "shipped"}]
    for i, o in enumerate(reviewed):
        n_reviews = 2 if i % 40 == 3 else 1                       # one order, several reviews
        for _ in range(n_reviews):
            created = (o[6] or o[3] + timedelta(days=20)).replace(hour=0, minute=0, second=0) + timedelta(days=1)
            msg = MULTILINE[(i // 25) % len(MULTILINE)] if i % 25 == 7 else (
                g.r.choice(COMMENTS) if g.r.random() < 0.4 else None)
            title = "Recomendo" if msg and g.r.random() < 0.2 else None
            rows["order_reviews"].append([g.hexid(), o[0], g.r.randint(1, 5), title, msg, created,
                                          g.ts(created, 2, 72)])
    for k in range(3):  # one review_id covering two different orders
        a, b = rows["order_reviews"][10 + k * 30], rows["order_reviews"][11 + k * 30]
        if a[1] != b[1]:
            # upstream: the rows of a shared review_id are copies of one review (same score, text, dates;
            # 789 of 789 in the full data, 2026-12-06), only order_id differs
            b[0], b[2:] = a[0], list(a[2:])
    return rows


def render(table: str, data: list[list[object]]) -> bytes:
    fname, cols = OLIST_TABLES[table]
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    w.writerow(cols)
    for row in data:
        w.writerow([fmt(v) for v in row])
    text = buf.getvalue()
    return (("﻿" + text) if table == "product_category_name_translation" else text).encode("utf-8")


def write(out: Path) -> dict[str, int]:
    out.mkdir(parents=True, exist_ok=True)
    counts = {}
    for table, data in build().items():
        (out / OLIST_TABLES[table][0]).write_bytes(render(table, data))
        counts[table] = len(data)
    return counts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    counts = write(Path(ap.parse_args().out))
    for t, n in counts.items():
        print(f"{t:36s} {n:6d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
