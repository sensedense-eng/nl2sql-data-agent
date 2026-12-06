"""Evaluator, self-checks and import on the synthetic fixture (stage 2, T12): the CI stand-in for BIRD.

Needs the fixture imported as database `bird` (CI: scripts/prepare_bird_dump.py + scripts/setup_bird.py with
DATA_AGENT_BIRD_DIR / DATA_AGENT_BIRD_LOCK pointing at tests/fixtures/bird_mini). Skipped when those
variables point elsewhere (a local machine with the real import). Every EX rule of bird_notes section 5 is
exercised against real PostgreSQL values with a crafted prediction.
"""
from __future__ import annotations

import sys
from decimal import Decimal

import pytest

from data_agent.bird.data import load_items, tables_by_db
from data_agent.bird.ex import score
from data_agent.bird.lock import LOCK_PATH, load_lock
from data_agent.bird.run_ex import MemoryStore, guard_predictor, raw_predictor, run
from data_agent.config import PROJECT_ROOT, load_settings
from data_agent.db.executor import Executor

FIX = PROJECT_ROOT / "tests" / "fixtures" / "bird_mini"
pytestmark = [pytest.mark.integration, pytest.mark.bird_mini]
if LOCK_PATH.resolve() != (FIX / "data_lock.json").resolve():
    pytest.skip("DATA_AGENT_BIRD_LOCK does not point at the fixture (CI sets it)", allow_module_level=True)


@pytest.fixture(scope="module")
def data():
    lock = load_lock()
    items, sha = load_items(lock)
    return lock, {it.question_id: it for it in items}, sha, tables_by_db(lock)


@pytest.fixture(scope="module")
def ex():
    with Executor.for_bird(load_settings(), max_rows=100_000, timeout_ms=30_000) as e:
        yield e


def test_import_verified_as_bird_ro(data):
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    from setup_bird import verify_import
    s = load_settings()
    lines = verify_import(s.pg_host, s.pg_port, s.password("bird_ro").get(), data[0], slow=False)
    assert any("38 rows" in line for line in lines)


def test_selfcheck_raw_excludes_only_the_failing_gold(data, ex):
    _, items, sha, _ = data
    rid, m = run(list(items.values()), "selfcheck-raw", ex, raw_predictor, MemoryStore(), config_name="t",
                 config={}, subset_spec={}, dataset="fixture", sha=sha)
    assert [(g["item_id"], g["outcome"]) for g in m["gold_failures"]] == [("10", "gold_error")]
    assert m["excluding_gold_failures"] == {"n": 11, "correct": 11, "ex_official": 1.0}
    assert m["not_identical"] == [] and m["wrong"] == []


def test_selfcheck_guard_passes_and_keeps_results(data, ex):
    _, items, sha, tables = data
    rid, m = run(list(items.values()), "selfcheck-guard", ex, guard_predictor(tables), MemoryStore(),
                 config_name="t", config={}, subset_spec={}, dataset="fixture", sha=sha)
    assert m["excluding_gold_failures"]["correct"] == 11 and m["not_identical"] == []


def _gold(ex, items, qid):
    return ex.run(items[qid].gold_sql, max_rows=None)


# (item, crafted prediction, ex_official, ex_set, ex_multiset): bird_notes section 5, one row per rule
RULES = [
    (1, "SELECT name FROM patron WHERE city = 'Lyon'", True, True, True),                    # order ignored
    (1, "SELECT name FROM patron WHERE city = 'Lyon' UNION ALL SELECT 'Ada'", True, True, False),  # duplicates
    (4, "SELECT city, name FROM patron WHERE patron_id = 3", False, False, False),             # column order
    (4, "SELECT name AS a, city AS b FROM patron WHERE patron_id = 3", True, True, True),     # names ignored
    (2, "SELECT AVG(amount)::float FROM sale", False, True, True),                             # Decimal vs float
    (11, "SELECT ROUND(AVG(goals)::numeric, 1) FROM scorer", True, True, True),                # 2.00 == 2.0
    (5, "SELECT CASE WHEN vip THEN 1 ELSE 0 END FROM patron WHERE patron_id = 2", True, False, False),  # True == 1
    (6, "SELECT name, city FROM patron WHERE city IS NULL", True, True, True),                 # NULL == NULL
    (7, "SELECT sale_id FROM sale WHERE amount > 20000", True, True, True),                    # empty == empty
    (9, "SELECT COUNT(*) FROM game", False, False, False),                                     # wrong value
]


@pytest.mark.parametrize("qid,pred,official,ex_set,multiset", RULES)
def test_ex_rule(data, ex, qid, pred, official, ex_set, multiset):
    s = score(_gold(ex, data[1], qid), ex.run(pred, max_rows=100_000))
    assert (s.outcome, s.ex_official, s.ex_set, s.ex_multiset) == ("ok", official, ex_set, multiset)


def test_value_types_are_what_the_rules_assume(data, ex):
    assert isinstance(_gold(ex, data[1], 2).rows[0][0], Decimal)
    assert isinstance(_gold(ex, data[1], 3).rows[0][0], float)
    assert _gold(ex, data[1], 5).rows == [(True,)]


def test_failure_outcomes(data, ex):
    items = data[1]
    assert score(_gold(ex, items, 0), ex.run("SELECT nope FROM patron")).outcome == "pred_error"
    assert score(_gold(ex, items, 0), None).outcome == "pred_rejected"
    slow = ex.run("SELECT count(*) FROM generate_series(1, 200000000)", timeout_ms=300)
    assert score(_gold(ex, items, 0), slow).outcome == "pred_timeout"
    many = ex.run("SELECT name FROM patron", max_rows=3)
    assert score(_gold(ex, items, 1), many).outcome == "pred_truncated"
    assert score(_gold(ex, items, 10), ex.run("SELECT 1")).outcome == "gold_error"
