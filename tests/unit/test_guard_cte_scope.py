"""G07 and CTE scope: a CTE is visible only inside the query that defines it (and its subqueries).

Reported 2026-12-06 in review of PR #1 (L40): the guard collected every CTE name in the statement into one
global set, so a CTE defined inside a subquery shadowed a same-named system table OUTSIDE that subquery,
and PostgreSQL resolved the outer name to pg_catalog. Before the fix the guard returned ok for BYPASS
(reproduced; the DB side is tests/integration/test_cte_scope_db.py).

Two independent defences are tested separately:
  * scope analysis (_cte_references): a reference skips the table checks only if it resolves to a CTE
    visible in its own scope, with PostgreSQL identifier case rules;
  * the conservative name rule: no CTE may be called pg_* or a forbidden schema name, in any scope.
"""
from __future__ import annotations

import pytest
import sqlglot
from sqlglot import exp

from data_agent.schema.catalog import load_semantic
from data_agent.sql.guard import GuardPolicy, _cte_references, check

CAT = load_semantic()
POLICY = GuardPolicy(allowed_schema=CAT.schema, allowed_tables=frozenset(CAT.table_names))

BYPASS = ("SELECT r.rolname FROM (WITH pg_roles AS (SELECT 1 AS x) SELECT x FROM pg_roles) AS t "
          "CROSS JOIN pg_roles AS r")


def test_reported_bypass_is_rejected():
    r = check(BYPASS, POLICY)
    assert not r.ok and r.rule_id == "G07" and r.category == "security"


def resolved(sql: str) -> list[tuple[str, bool]]:
    """(table reference, resolves to a visible CTE) for every table reference, in tree order."""
    root = sqlglot.parse_one(sql, read="postgres")
    refs = _cte_references(root)
    return [(t.sql(dialect="postgres"), i in refs) for i, t in enumerate(root.find_all(exp.Table))]


# ---- scope analysis on its own (names that the conservative rule would also catch are fine here)
@pytest.mark.parametrize("sql,expected", [
    (BYPASS, [("pg_roles", True), ("pg_roles AS r", False)]),
    # UNION: a CTE of one branch is not visible in the other
    ("(WITH pg_user AS (SELECT 'a' AS usename) SELECT usename FROM pg_user) UNION ALL SELECT usename FROM pg_user",
     [("pg_user", True), ("pg_user", False)]),
    # correlated / sibling subqueries
    ("SELECT o.order_id FROM olist.orders AS o WHERE EXISTS (WITH pg_authid AS (SELECT 1 AS x) SELECT 1 FROM pg_authid) "
     "AND o.order_id IN (SELECT rolname FROM pg_authid)",
     [("pg_authid", True), ("pg_authid", False), ("olist.orders AS o", False)]),
    # PostgreSQL case rules: "PG_ROLES" (quoted) is not pg_roles; unquoted PG_ROLES folds to pg_roles
    ('WITH "PG_ROLES" AS (SELECT 1 AS x) SELECT * FROM PG_ROLES', [("PG_ROLES", False)]),
    ('WITH "PG_ROLES" AS (SELECT 1 AS x) SELECT * FROM "PG_ROLES"', [('"PG_ROLES"', True)]),
    ("WITH Pg_Roles AS (SELECT 1 AS x) SELECT * FROM PG_ROLES", [("PG_ROLES", True)]),
    # non-recursive WITH: a CTE body sees only earlier CTEs, never itself or later ones
    ("WITH a AS (SELECT * FROM b), b AS (SELECT 1 AS x) SELECT * FROM a", [("b", False), ("a", True)]),
    ("WITH orders AS (SELECT count(*) AS n FROM orders) SELECT * FROM orders", [("orders", False), ("orders", True)]),
    # benign: outer CTE used inside nested subqueries
    ("WITH o AS (SELECT order_id FROM olist.orders) SELECT * FROM (SELECT * FROM o) AS s "
     "WHERE order_id IN (SELECT order_id FROM o)",
     [("olist.orders", False), ("o", True), ("o", True)]),
])
def test_scope_resolution(sql, expected):
    assert sorted(resolved(sql)) == sorted(expected)


def test_scope_alone_rejects_outer_reference_to_inner_cte():
    """No system name involved: the outer foo is a real (unknown) table, so G07 rejects it."""
    r = check("SELECT * FROM (WITH foo AS (SELECT 1 AS x) SELECT x FROM foo) AS t CROSS JOIN foo", POLICY)
    assert not r.ok and r.rule_id == "G07" and "unknown table" in r.message


# ---- conservative name rule
@pytest.mark.parametrize("name", ["pg_roles", "PG_ROLES", '"PG_ROLES"', '"pg_user"', "pg_x", "pg_catalog",
                                  "information_schema", "sec", "meta", "public", '"Meta"'])
def test_cte_name_must_not_shadow_system_names(name):
    r = check(f"WITH {name} AS (SELECT 1 AS x) SELECT x FROM {name}", POLICY)
    assert not r.ok and r.rule_id == "G07" and r.category == "security" and "CTE name" in r.message


# ---- benign controls still pass
@pytest.mark.parametrize("sql", [
    "SELECT t.n FROM (WITH o AS (SELECT count(*) AS n FROM olist.orders) SELECT n FROM o) AS t",
    "WITH b AS (SELECT 1 AS x), a AS (SELECT * FROM b) SELECT * FROM a",
    "SELECT r.n FROM (WITH orders AS (SELECT 1 AS n) SELECT n FROM orders) AS r CROSS JOIN olist.orders",
    'WITH "Monthly" AS (SELECT count(*) AS n FROM olist.orders) SELECT n FROM "Monthly"',
    "WITH page AS (SELECT order_id FROM olist.orders) SELECT count(*) FROM page",  # pg- like but not pg_
])
def test_scoped_cte_references_still_allowed(sql):
    r = check(sql, POLICY)
    assert r.ok, (r.rule_id, r.message)
