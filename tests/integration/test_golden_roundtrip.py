"""The guard regenerates SQL from the AST: for every golden gold_sql the regenerated SQL must return
exactly the rows the original returns (same role, same order)."""
from __future__ import annotations

import pytest

from conftest import connect
from data_agent.sql.guard import check
from golden_items import ITEMS, POLICY

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("item", ITEMS, ids=lambda it: it["id"])
def test_guard_regenerated_sql_returns_same_rows(item):
    guarded = check(item["gold_sql"], POLICY).sql
    with connect(item["role"]) as conn:
        original = conn.execute(item["gold_sql"]).fetchall()
        regenerated = conn.execute(guarded).fetchall()
    assert regenerated == original
