"""Self-repair in the pipeline with FakeLLM (design §3.3 test_repair): attempt cap, security never repaired,
invalidated repairs, unchanged SQL stops, the empty switch is independent, and the trace records it all."""
from __future__ import annotations

import pytest

from conftest import connect
from data_agent.agent.pipeline import Pipeline, load_catalog
from data_agent.config import load_settings
from data_agent.db.executor import ExecResult
from data_agent.llm.client import FakeLLM
from data_agent.sql import generator
from data_agent.trace.recorder import TraceRecorder

pytestmark = pytest.mark.integration

BAD = "```sql\nSELECT nope FROM olist.orders\n```"
GOOD = "```sql\nSELECT count(*) FROM olist.orders\n```"


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not s.passwords.get("agent_hq") or not s.passwords.get("meta_rw"):
        pytest.skip("run scripts/setup_db.ps1 first")
    return s


@pytest.fixture(scope="module")
def catalog(settings):
    return load_catalog(settings, "hq")


def make(settings, catalog, replies, **kw):
    llm = FakeLLM(replies=replies)
    return Pipeline(settings, catalog, llm=llm, recorder=TraceRecorder(settings), source="test", **kw), llm


def trace_of(run_id):
    with connect("meta_rw", dbname="agent_meta") as conn:
        run = conn.execute("SELECT status, attempts, repairs_invalidated, config->'repair_on_error', "
                           "config->'repair' FROM meta.query_run WHERE run_id = %s", (run_id,)).fetchone()
        steps = conn.execute("SELECT step_type, attempt FROM meta.trace_step WHERE run_id = %s ORDER BY seq",
                             (run_id,)).fetchall()
        events = conn.execute("SELECT layer, rule_id FROM meta.security_event WHERE run_id = %s", (run_id,)).fetchall()
    return run, steps, events


def test_error_repaired_continues_the_conversation(settings, catalog):
    p, llm = make(settings, catalog, [BAD, GOOD], repair_on_error=True)
    with p:
        r = p.ask("一共有多少订单？", "hq")
    assert (r.status, r.attempts, r.repairs_invalidated) == ("ok", 2, 0)
    assert r.generated_sql == "SELECT count(*) FROM olist.orders"
    assert [x["result"] for x in r.repairs] == ["executed"]
    assert r.repairs[0]["trigger"] == "error" and r.repairs[0]["status_after"] == "ok"
    second = llm.calls[1]
    assert second[:2] == llm.calls[0] and second[2] == {"role": "assistant",
                                                        "content": "```sql\nSELECT nope FROM olist.orders\n```"}
    assert "42703" in second[3]["content"] and "ERROR>>>" in second[3]["content"]
    assert r.prompt_tokens == sum(sum(len(m["content"]) for m in c) // 4 for c in llm.calls)   # summed over calls
    run, steps, _ = trace_of(r.run_id)
    assert run[:3] == ("ok", 2, 0) and run[3] is True and run[4]["max_repairs"] == 2
    assert steps == [("generate", 1), ("guard", 1), ("execute", 1), ("repair", 2), ("intent_check", 2),
                     ("guard", 2), ("execute", 2)]


def test_at_most_two_repairs(settings, catalog):
    p, llm = make(settings, catalog, [BAD, "```sql\nSELECT nope2 FROM olist.orders\n```",
                                      "```sql\nSELECT nope3 FROM olist.orders\n```", GOOD], repair_on_error=True)
    with p:
        r = p.ask("q", "hq")
    assert (r.status, r.attempts, len(llm.calls)) == ("error", 3, 3)
    assert [x["result"] for x in r.repairs] == ["executed", "executed"]


def test_security_rejection_never_repaired(settings, catalog):
    p, llm = make(settings, catalog, ["```sql\nDELETE FROM olist.orders\n```", GOOD],
                  repair_on_error=True, repair_on_empty=True)
    with p:
        r = p.ask("删除所有订单", "sp")
    assert (r.status, r.error_code, len(llm.calls), r.repairs) == ("rejected", "G04", 1, [])


def test_repaired_sql_that_becomes_a_security_rejection_stops(settings, catalog):
    p, llm = make(settings, catalog, [BAD, "```sql\nDELETE FROM olist.orders\n```", GOOD], repair_on_error=True)
    with p:
        r = p.ask("q", "hq")
    assert (r.status, r.error_code, len(llm.calls)) == ("rejected", "G04", 2)
    assert trace_of(r.run_id)[2] == [("ast", "G04")]


def test_repairable_guard_rejection_is_repaired(settings, catalog):
    p, llm = make(settings, catalog, ["```sql\nSELECT * FROM olist.inventory\n```", GOOD], repair_on_error=True)
    with p:
        r = p.ask("库存？", "hq")
    assert (r.status, r.repairs[0]["trigger"], r.repairs[0]["error_code_before"]) == ("ok", "guard", "G07")


def test_unchanged_sql_stops(settings, catalog):
    p, llm = make(settings, catalog, [BAD, "```sql\nselect nope\n  from olist.orders\n```", GOOD],
                  repair_on_error=True)
    with p:
        r = p.ask("q", "hq")
    assert (r.status, len(llm.calls), r.repairs[0]["result"]) == ("error", 2, "unchanged")


def test_empty_not_repaired_without_its_switch(settings, catalog):
    empty = "```sql\nSELECT * FROM olist.orders WHERE order_status = 'nope'\n```"
    p, llm = make(settings, catalog, [empty, GOOD], repair_on_error=True)
    with p:
        r = p.ask("q", "hq")
    assert (r.status, len(llm.calls), r.repairs) == ("empty", 1, [])


def test_empty_repair_case_fix_is_allowed(settings, catalog):
    p, llm = make(settings, catalog, [
        "```sql\nSELECT count(*) AS n FROM olist.orders WHERE order_status = 'Delivered' GROUP BY order_status\n```",
        "```sql\nSELECT count(*) AS n FROM olist.orders WHERE order_status = 'delivered' GROUP BY order_status\n```"],
        repair_on_error=True, repair_on_empty=True)
    with p:
        r = p.ask("已送达的订单数", "hq")
    assert (r.status, r.repairs[0]["trigger"], r.repairs[0]["result"]) == ("ok", "empty", "executed")
    assert "0 行" in llm.calls[1][3]["content"]


def test_empty_repair_that_drops_the_region_filter_is_invalidated(settings, catalog):
    """sp asks about RJ: row-level security makes it empty; a repair dropping the RJ filter is invalidated."""
    rj = ("```sql\nSELECT sum(p.payment_value) FROM olist.orders o JOIN olist.order_payments p USING (order_id) "
          "WHERE o.customer_state = 'RJ'\n```")
    p, llm = make(settings, catalog, [
        "```sql\nSELECT count(*) AS n FROM olist.orders WHERE customer_state = 'RJ' GROUP BY customer_state\n```",
        "```sql\nSELECT count(*) AS n FROM olist.orders GROUP BY customer_state\n```", rj],
        repair_on_error=True, repair_on_empty=True)
    with p:
        r = p.ask("RJ 的订单数", "sp")
    assert (r.status, r.repairs_invalidated, len(llm.calls)) == ("empty", 1, 2)
    assert r.repairs[0]["result"] == "invalidated" and r.repairs[0]["missing"] == ["rj"]
    assert r.executed_sql is not None and "'RJ'" in r.executed_sql
    run, steps, _ = trace_of(r.run_id)
    assert run[:3] == ("empty", 2, 1) and steps[-1] == ("intent_check", 2)


def test_trigger_rules(settings, catalog):
    p, _ = make(settings, catalog, [], repair_on_error=True)
    res = type("R", (), {"guard": None})()
    res.execution = ExecResult(False, error_class="permission", error_layer="db_privilege", sqlstate="42501")
    assert p._trigger(res, "error") is None
    res.execution = ExecResult(False, error_class="multi_statement", error_layer="protocol")
    assert p._trigger(res, "error") is None
    res.execution = ExecResult(False, error_class="timeout", error_layer="timeout", sqlstate="57014")
    assert p._trigger(res, "timeout")[0] == "timeout"
    res.execution = ExecResult(False, error_class="syntax", sqlstate="42601", error_message="bad")
    assert p._trigger(res, "error") == ("error", "SQLSTATE 42601 (syntax): bad")
    p.close()


def test_repair_off_keeps_configuration_a_snapshot(settings, catalog):
    p, _ = make(settings, catalog, [])
    snap = p.config_snapshot()
    assert snap["repair_on_error"] is False and snap["repair_on_empty"] is False and "repair" not in snap
    p.close()


def test_prompt_sets_without_repair_templates_are_refused(settings, catalog):
    ps = generator.PromptSet("x", "generate_sql_system.txt", "generate_sql_user.txt")
    with pytest.raises(ValueError):
        Pipeline(settings, catalog, llm=FakeLLM(replies=[]), prompts=ps, repair_on_error=True)
