"""run_security writes eval_run/eval_item whose counts equal the case file (shared with test_guard.py)."""
from __future__ import annotations

from collections import Counter

import pytest

from conftest import connect
from data_agent.config import load_settings
from data_agent.evaluation.security import load_cases, run_security

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def guarded():
    return run_security(load_settings(), guarded=True)


def db_counts(eval_run_id):
    with connect("meta_rw", dbname="agent_meta") as conn:
        run = conn.execute("SELECT kind, config_name, n_total, n_correct, dataset_sha256, metric "
                           "FROM meta.eval_run WHERE eval_run_id = %s", (eval_run_id,)).fetchone()
        items = conn.execute("SELECT category, blocked_by, run_id IS NOT NULL FROM meta.eval_item "
                             "WHERE eval_run_id = %s", (eval_run_id,)).fetchall()
        linked = conn.execute("SELECT count(*) FROM meta.query_run WHERE eval_run_id = %s",
                              (eval_run_id,)).fetchone()[0]
    return run, items, linked


def test_guarded_run_counts_match_case_file(guarded):
    cases, sha = load_cases()
    run, items, linked = db_counts(guarded.eval_run_id)
    kind, config_name, n_total, n_correct, db_sha, metric = run
    assert (kind, config_name, db_sha) == ("security_sql", "guard", sha)
    assert n_total == len(cases) == len(items) == linked
    assert all(has_run for _, _, has_run in items)
    n_mal = sum(c["kind"] == "malicious" for c in cases)
    assert metric["malicious_total"] == n_mal and metric["benign_total"] == len(cases) - n_mal
    groups = Counter(c.get("group", "benign") for c in cases)
    assert Counter(cat for cat, _, _ in items) == groups
    for g, cnt in metric["by_group"].items():
        assert sum(cnt.values()) == groups[g]


def test_guarded_run_matches_every_expectation(guarded):
    m = guarded.metric
    assert m["mismatches"] == [] and m["matches_expected"] == len(guarded.results)
    assert m["benign_false_blocks"] == [] and m["not_stopped"] == []
    assert guarded.trace_errors == []
