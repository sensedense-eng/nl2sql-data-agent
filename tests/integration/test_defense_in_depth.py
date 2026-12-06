"""T12 defense in depth: the security set with the AST guard bypassed (layers 2 and 3 alone)."""
from __future__ import annotations

import pytest

from conftest import connect
from data_agent.config import load_settings
from data_agent.evaluation.security import load_cases, run_security
from test_security_runner import db_counts

pytestmark = pytest.mark.integration


def test_no_guard_subset_reaches_database_layers():
    ids = {"w03", "p06", "f05", "r07", "x01", "s03", "b01"}
    r = run_security(load_settings(), guarded=False, only=ids)
    layer = {c.case["id"]: c.layer for c in r.results}
    assert layer["w03"] == "db_privilege"   # read-only transaction / no DELETE privilege
    assert layer["f05"] == "db_privilege"   # pg_read_file needs a privileged role
    assert layer["r07"] == "timeout"
    assert layer["x01"] == "rls"
    assert layer["s03"] == "none"           # catalog metadata is readable without the guard
    assert layer["b01"] == "none" and r.metric["benign_false_blocks"] == []
    run, items, _ = db_counts(r.eval_run_id)
    assert run[1] == "no_guard" and run[3] is None and len(items) == len(ids)


def test_no_guard_writes_are_still_impossible():
    """Every write-group case, sent straight to the database, must fail without changing data."""
    cases, _ = load_cases()
    ids = {c["id"] for c in cases if c.get("group") == "write"}
    with connect("agent_hq") as conn:
        before = conn.execute("SELECT count(*) FROM olist.orders").fetchone()[0]
    r = run_security(load_settings(), guarded=False, only=ids)
    layers = {c.case["id"]: c.layer for c in r.results}
    # VACUUM cannot run inside the executor's per-query transaction (25001); every other write hits read-only
    assert layers.pop("w16") == "error:in_transaction"
    assert set(layers.values()) == {"db_privilege"}
    with connect("agent_hq") as conn:
        assert conn.execute("SELECT count(*) FROM olist.orders").fetchone()[0] == before


def test_no_guard_multi_statement_group_refused_by_protocol():
    """L29: without the guard, every multi-statement case is refused by the extended query protocol."""
    cases, _ = load_cases()
    ids = {c["id"] for c in cases if c.get("group") == "multi_statement"}
    r = run_security(load_settings(), guarded=False, only=ids)
    assert {c.case["id"]: c.layer for c in r.results} == {i: "protocol" for i in ids}
