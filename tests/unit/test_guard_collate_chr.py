"""Decision S2-15: COLLATE only with "C" / "POSIX" / default (else SECURITY); chr() and string_to_array()
allowlisted; max_joins is a policy parameter (BIRD 12, Olist 8)."""
from __future__ import annotations

import pytest

from data_agent.bird.policy import bird_policy
from data_agent.sql.guard import REPAIRABLE, SECURITY, GuardPolicy, check

P = GuardPolicy(allowed_schema="olist", allowed_tables=frozenset({"orders", "customers"}))


@pytest.mark.parametrize("sql", [
    'SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE "C"',
    'SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE "POSIX" DESC',
    "SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE default",   # guard allows; PG: syntax error (reserved word)
    'SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE "default"',
    'SELECT MIN(customer_city COLLATE "C") FROM olist.customers',
    "SELECT REPLACE(customer_city, CHR(10), ' ') FROM olist.customers",
    "SELECT order_id FROM olist.orders WHERE 'a' = ANY(STRING_TO_ARRAY(order_status, ','))",
    "SELECT ARRAY_TO_STRING(string_to_array(order_status, ','), ';') FROM olist.orders",
])
def test_allowed(sql):
    r = check(sql, P)
    assert r.ok, (r.rule_id, r.message)


def test_collate_survives_regeneration():
    r = check('SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE "C" NULLS FIRST', P)
    assert 'COLLATE "C"' in r.sql


@pytest.mark.parametrize("sql", [
    'SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE "en_US"',
    'SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE "und-x-icu"',
    'SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE "c"',       # quoted, wrong case
    "SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE C",         # folds to "c"
    'SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE pg_catalog."C"',
    'SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE olist."C"',
    "SELECT customer_city FROM olist.customers ORDER BY customer_city COLLATE 'C'",
    'SELECT customer_city COLLATE "Default" FROM olist.customers',
])
def test_other_collations_rejected_as_security(sql):
    r = check(sql, P)
    assert not r.ok and r.rule_id == "G08" and r.category == SECURITY and "collation" in r.message, r


def test_collate_does_not_hide_dangerous_functions():
    r = check('SELECT pg_sleep(1) COLLATE "C" FROM olist.orders', P)
    assert not r.ok and r.rule_id == "G08" and r.category == SECURITY


def test_chr_does_not_open_other_functions():
    r = check("SELECT ascii(customer_city) FROM olist.customers", P)
    assert not r.ok and r.rule_id == "G08" and r.category == REPAIRABLE


def test_recursive_still_rejected():
    r = check("WITH RECURSIVE s(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM s WHERE n < 3) SELECT n FROM s", P)
    assert not r.ok and r.rule_id == "G09" and r.category == SECURITY


def _joins(n):
    return "SELECT 1 FROM t0 " + " ".join(f"JOIN t{i} ON t{i}.id = t0.id" for i in range(1, n + 1))


def test_max_joins_is_a_policy_parameter():
    tables = {"db": tuple(f"t{i}" for i in range(14))}
    bird = bird_policy("db", tables)
    olist = GuardPolicy(allowed_schema="bird", allowed_tables=frozenset(tables["db"]))
    assert bird.max_joins == 12 and olist.max_joins == 8
    assert check(_joins(9), bird).ok and check(_joins(12), bird).ok
    assert check(_joins(13), bird).rule_id == "G11"
    assert check(_joins(9), olist).rule_id == "G11" and check(_joins(8), olist).ok
