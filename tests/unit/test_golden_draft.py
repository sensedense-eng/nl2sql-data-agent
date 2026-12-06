"""Golden questions (draft and signed): well-formed, metric stated, and every gold_sql passes the guard.

If the guard rejected a gold_sql, the pipeline could never produce the right answer for that question.
"""
from __future__ import annotations

import pytest

from data_agent.config import APP_ROLES
from data_agent.sql.guard import check
from golden_items import ITEMS, POLICY


def test_ids_unique_and_count():
    ids = [it["id"] for it in ITEMS]
    assert len(ids) == len(set(ids)) and len(ids) >= 20


@pytest.mark.parametrize("item", ITEMS, ids=lambda it: it["id"])
def test_item_shape(item):
    assert {"id", "question", "role", "gold_sql", "reviewed_by", "reviewed_on"} <= set(item)
    assert "口径" in item["question"], "every question states its metric definition"
    assert item["role"] in APP_ROLES.values()
    assert bool(item["reviewed_by"]) == bool(item["reviewed_on"])
    if item.get("naive_sql"):
        assert item.get("trap"), "naive_sql is only for trap items"


@pytest.mark.parametrize("item", ITEMS, ids=lambda it: it["id"])
def test_gold_sql_passes_guard_unchanged_except_limit(item):
    r = check(item["gold_sql"], POLICY)
    assert r.ok, (r.rule_id, r.message)
    assert all(rw.startswith("G10: added LIMIT") for rw in r.rewrites), r.rewrites
