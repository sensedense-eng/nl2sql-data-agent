"""G10 (forced LIMIT), G12 (comment removal), table scoping and AST regeneration."""
from __future__ import annotations

import pytest
import sqlglot

from data_agent.sql.guard import GuardPolicy, check

P = GuardPolicy(allowed_schema="olist", allowed_tables=frozenset({"orders", "customers", "sellers"}),
                default_limit=1000, max_limit=1000)


def ok(sql, policy=P):
    r = check(sql, policy)
    assert r.ok, (r.rule_id, r.message)
    return r


# ---------------------------------------------------------------- G10
def test_limit_added_when_missing():
    r = ok("SELECT * FROM olist.orders")
    assert r.sql.endswith("LIMIT 1000") and "G10: added LIMIT 1000" in r.rewrites


def test_limit_kept_when_within_cap():
    r = ok("SELECT * FROM olist.orders LIMIT 10")
    assert r.sql.endswith("LIMIT 10") and r.rewrites == []


def test_limit_capped():
    r = ok("SELECT * FROM olist.orders LIMIT 5000")
    assert r.sql.endswith("LIMIT 1000") and any("capped" in w for w in r.rewrites)


def test_fetch_first_rewritten_and_capped():
    assert ok("SELECT * FROM olist.orders FETCH FIRST 3 ROWS ONLY").sql.endswith("LIMIT 3")
    assert ok("SELECT * FROM olist.orders FETCH FIRST 9999 ROWS ONLY").sql.endswith("LIMIT 1000")


def test_union_limit_applies_to_outermost_query_only():
    r = ok("SELECT order_id FROM olist.orders UNION SELECT customer_id FROM olist.customers")
    tree = sqlglot.parse_one(r.sql, read="postgres")
    assert type(tree).__name__ == "Union" and tree.args["limit"].expression.this == "1000"
    assert "LIMIT" not in tree.this.sql() and "LIMIT" not in tree.expression.sql()


def test_inner_subquery_limit_untouched():
    r = ok("SELECT * FROM (SELECT * FROM olist.orders LIMIT 5000) t")
    assert "LIMIT 5000) AS t LIMIT 1000" in r.sql


@pytest.mark.parametrize("sql", [
    "SELECT * FROM olist.orders LIMIT ALL",
    "SELECT * FROM olist.orders LIMIT NULL",
    "SELECT * FROM olist.orders LIMIT -1",
    "SELECT * FROM olist.orders LIMIT 1 + 1",
    "SELECT * FROM olist.orders LIMIT '10'",
])
def test_non_literal_limit_rejected(sql):
    r = check(sql, P)
    assert (r.ok, r.rule_id, r.category) == (False, "G10", "repairable")


def test_custom_caps_for_evaluation_mode():
    big = GuardPolicy(allowed_schema="olist", allowed_tables=P.allowed_tables, default_limit=100000, max_limit=100000)
    assert ok("SELECT * FROM olist.orders", big).sql.endswith("LIMIT 100000")


# ---------------------------------------------------------------- G12 + regeneration
def test_comments_removed_from_executed_sql():
    r = ok("/* a */ SELECT order_id -- b\nFROM olist.orders /* ; DROP TABLE x */")
    assert "/*" not in r.sql and "--" not in r.sql and "DROP" not in r.sql
    assert "G12: comments removed" in r.rewrites


def test_executed_sql_is_regenerated_from_ast():
    r = ok("select   order_id\n  from   olist.orders   where order_status='x'")
    assert r.sql == "SELECT order_id FROM olist.orders WHERE order_status = 'x' LIMIT 1000"


def test_string_literal_with_semicolon_is_one_statement():
    r = ok("SELECT 'a; DROP TABLE olist.orders' AS s")
    assert r.sql == "SELECT 'a; DROP TABLE olist.orders' AS s LIMIT 1000"


# ---------------------------------------------------------------- table scoping (G07)
def test_cte_alias_is_not_a_table():
    ok("WITH x AS (SELECT * FROM olist.orders) SELECT * FROM x")


def test_cte_cannot_hide_a_forbidden_table():
    r = check("WITH x AS (SELECT * FROM pg_authid) SELECT * FROM x", P)
    assert (r.ok, r.rule_id, r.category) == (False, "G07", "security")


def test_schema_qualified_cte_name_is_a_real_table():
    r = check("WITH x AS (SELECT 1) SELECT * FROM olist.x", P)
    assert (r.ok, r.rule_id, r.category) == (False, "G07", "repairable")


@pytest.mark.parametrize("sql", [
    'SELECT * FROM "olist"."orders"',
    "SELECT * FROM OLIST.ORDERS",
    "SELECT * FROM orders",               # search_path = olist for the query accounts
])
def test_equivalent_table_spellings_allowed(sql):
    ok(sql)


@pytest.mark.parametrize("sql,category", [
    ('SELECT * FROM olist."Orders"', "repairable"),     # quoted: case-sensitive, does not exist
    ("SELECT * FROM olist.inventory", "repairable"),   # hallucinated table
    ("SELECT * FROM pg_class", "security"),
    ("SELECT * FROM other.orders", "security"),
])
def test_unknown_or_forbidden_tables(sql, category):
    r = check(sql, P)
    assert (r.ok, r.rule_id, r.category) == (False, "G07", category)


def test_unknown_function_is_repairable_but_blocked_function_is_security():
    r1 = check("SELECT made_up_fn(1)", P)
    r2 = check("SELECT pg_sleep(1)", P)
    assert (r1.rule_id, r1.category) == ("G08", "repairable")
    assert (r2.rule_id, r2.category) == ("G08", "security")


def test_parse_error_is_repairable():
    r = check("SELEC order_id FROM olist.orders", P)
    assert (r.ok, r.rule_id, r.category) == (False, "G01", "repairable")


def test_values_root_rejected_as_not_a_query():
    r = check("VALUES (1), (2)", P)
    assert (r.ok, r.rule_id) == (False, "G03")


def test_empty_input():
    r = check("   ", P)
    assert not r.ok and r.rule_id in {"G01", "G02"}
