"""Golden runner mechanics with FakeLLM (no network): gold replayed as the prediction scores EX on every item."""
from __future__ import annotations

import pytest

from conftest import connect
from data_agent.config import load_settings
from data_agent.db.executor import Executor
from data_agent.evaluation.golden import ROLE_OF_ACCOUNT, load_items, run_golden
from data_agent.llm.client import FakeLLM

pytestmark = pytest.mark.integration


def fence(sql: str) -> str:
    return f"```sql\n{sql}\n```"


def test_replaying_gold_scores_full_ex_and_writes_eval_rows():
    items, _ = load_items(include_unsigned=True)
    llm = FakeLLM(replies=[fence(it["gold_sql"]) for it in items])
    run = run_golden(load_settings(), llm, include_unsigned=True, config_name="test_replay_gold")
    for level in ("ex_set", "ex_multiset", "ex_ordered"):
        assert run.metric[f"{level}_correct"] == run.metric["n"] == len(items), level
    # the prediction ran as the item's role (gold too: otherwise the role items above could not all match)
    assert [g.result.role for g in run.results] == [ROLE_OF_ACCOUNT[it["role"]] for it in items]
    with connect("meta_rw", dbname="agent_meta") as conn:
        kind, n_total, n_correct = conn.execute(
            "SELECT kind, n_total, n_correct FROM meta.eval_run WHERE eval_run_id = %s", (run.eval_run_id,)).fetchone()
        n_items = conn.execute("SELECT count(*) FROM meta.eval_item WHERE eval_run_id = %s AND correct",
                               (run.eval_run_id,)).fetchone()[0]
    assert (kind, n_total, n_correct, n_items) == ("olist_golden", len(items), len(items), len(items))


def test_trap_naive_sql_is_scored_wrong():
    items, _ = load_items(include_unsigned=True)
    traps = [it for it in items if it.get("naive_sql")]
    llm = FakeLLM(replies=[fence(it["naive_sql"]) for it in traps])
    run = run_golden(load_settings(), llm, include_unsigned=True, only={it["id"] for it in traps},
                     config_name="test_replay_naive")
    assert run.metric["ex_set_correct"] == run.metric["ex_multiset_correct"] == 0 and set(run.metric["wrong"]) == {it["id"] for it in traps}


def test_signed_only_by_default():
    items, _ = load_items()
    assert all(it["reviewed_by"] and it["reviewed_on"] for it in items)


def test_role_items_answer_differs_by_account():
    """Scoring a role item under the wrong account would change its gold answer: the role field matters."""
    items = [it for it in load_items()[0] if it["role"] != "agent_hq"]
    assert len(items) == 3
    s = load_settings()
    with Executor.for_role(s, "hq") as hq:
        for it in items:
            with Executor.for_role(s, ROLE_OF_ACCOUNT[it["role"]]) as own:
                assert own.run(it["gold_sql"]).rows != hq.run(it["gold_sql"]).rows, it["id"]
