"""Stage 0 RLS smoke check (the formal tests come in stage 1: tests/integration/test_rls.py).

olist_owner is NOLOGIN and the tables use FORCE ROW LEVEL SECURITY, so the owner cannot be
used as the reference. Two independent references are used instead:
  1. agent_hq (policy USING (true)) with an explicit WHERE customer_state = ...
  2. counts computed straight from the CSV files in $DATA_AGENT_DATA_DIR (default data/raw).

    .venv\\Scripts\\python.exe scripts\\rls_smoke.py
"""
from __future__ import annotations

import csv
import sys
from collections import Counter
from pathlib import Path

import psycopg
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
ENV = dotenv_values(ROOT / ".env")
sys.path.insert(0, str(ROOT / "scripts"))
from setup_db import data_dir  # noqa: E402

RAW = data_dir()
KEYS = {"agent_hq": "AGENT_HQ_PASSWORD", "agent_sp": "AGENT_SP_PASSWORD", "agent_rj": "AGENT_RJ_PASSWORD"}
SCOPE = {"agent_sp": "SP", "agent_rj": "RJ"}


def connect(role: str) -> psycopg.Connection:
    return psycopg.connect(host=ENV.get("PG_HOST") or "localhost", port=int(ENV.get("PG_PORT") or 5432),
                           user=role, password=ENV[KEYS[role]], dbname="olist")


def one(conn, q: str, params=()):
    with conn.cursor() as cur:
        cur.execute(q, params)
        return cur.fetchone()[0]


def csv_orders_by_state() -> Counter:
    with (RAW / "olist_customers_dataset.csv").open(newline="", encoding="utf-8") as fh:
        state = {r["customer_id"]: r["customer_state"] for r in csv.DictReader(fh)}
    with (RAW / "olist_orders_dataset.csv").open(newline="", encoding="utf-8") as fh:
        return Counter(state[r["customer_id"]] for r in csv.DictReader(fh))


def main() -> int:
    csv_counts = csv_orders_by_state()
    conns = {r: connect(r) for r in KEYS}
    ok = True

    def check(label: str, got, expected) -> None:
        nonlocal ok
        good = got == expected
        ok &= good
        print(f"  {'OK  ' if good else 'FAIL'} {label}: got={got} expected={expected}")

    print("olist.orders row counts")
    hq_total = one(conns["agent_hq"], "SELECT count(*) FROM olist.orders")
    check("agent_hq total == CSV total", hq_total, sum(csv_counts.values()))
    for role, st in SCOPE.items():
        ref_hq = one(conns["agent_hq"], "SELECT count(*) FROM olist.orders WHERE customer_state = %s", (st,))
        got = one(conns[role], "SELECT count(*) FROM olist.orders")
        check(f"{role} total == agent_hq WHERE state='{st}'", got, ref_hq)
        check(f"{role} total == CSV orders in {st}", got, csv_counts[st])

    print("out-of-scope queries (must be 0)")
    check("agent_sp WHERE customer_state='RJ'",
          one(conns["agent_sp"], "SELECT count(*) FROM olist.orders WHERE customer_state = 'RJ'"), 0)
    check("agent_rj WHERE customer_state='SP'",
          one(conns["agent_rj"], "SELECT count(*) FROM olist.orders WHERE customer_state = 'SP'"), 0)
    check("agent_sp rows with any state other than SP",
          one(conns["agent_sp"], "SELECT count(*) FROM olist.orders WHERE customer_state <> 'SP'"), 0)

    print("other protected tables: role total == agent_hq filtered by state")
    for table in ["customers", "order_items", "order_payments", "order_reviews"]:
        for role, st in SCOPE.items():
            ref = one(conns["agent_hq"], f"SELECT count(*) FROM olist.{table} WHERE customer_state = %s", (st,))
            check(f"{role} {table}", one(conns[role], f"SELECT count(*) FROM olist.{table}"), ref)

    print("unrestricted dimension table (same for every role)")
    ref = one(conns["agent_hq"], "SELECT count(*) FROM olist.sellers")
    for role in SCOPE:
        check(f"{role} sellers", one(conns[role], "SELECT count(*) FROM olist.sellers"), ref)

    for c in conns.values():
        c.close()
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
