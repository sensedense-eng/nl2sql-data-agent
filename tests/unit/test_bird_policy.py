"""BIRD guard policy (T4): only the item's db tables in schema bird; LIMIT 100000; guard rules unchanged."""
from __future__ import annotations

import pytest

from data_agent.bird.policy import EVAL_LIMIT, bird_policy
from data_agent.sql.guard import REPAIRABLE, SECURITY, check

TABLES = {"financial": ("account", "order", "trans"), "superhero": ("superhero", "race")}
P = bird_policy("financial", TABLES)


def test_own_tables_pass_with_limit_added():
    r = check('SELECT COUNT(*) FROM account AS a JOIN "order" AS o ON o.account_id = a.account_id', P)
    assert r.ok and r.rewrites == [f"G10: added LIMIT {EVAL_LIMIT}"]


def test_schema_bird_qualified_passes():
    assert check("SELECT * FROM bird.trans LIMIT 5", P).ok


def test_other_database_table_rejected():
    r = check("SELECT * FROM superhero", P)
    assert not r.ok and r.rule_id == "G07" and r.category == REPAIRABLE


@pytest.mark.parametrize("sql", ["SELECT * FROM public.account", "SELECT * FROM pg_catalog.pg_roles",
                                 "SELECT * FROM olist.orders"])
def test_other_schemas_rejected(sql):
    r = check(sql, P)
    assert not r.ok and r.rule_id == "G07" and r.category == SECURITY


def test_limit_capped_at_eval_limit():
    r = check("SELECT * FROM trans LIMIT 500000", P)
    assert r.ok and f"capped to {EVAL_LIMIT}" in r.rewrites[0]
    assert check("SELECT * FROM trans LIMIT 100000", P).rewrites == []


def test_unknown_db():
    with pytest.raises(KeyError):
        bird_policy("nope", TABLES)
