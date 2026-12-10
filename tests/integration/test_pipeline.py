"""Pipeline end to end with FakeLLM (no network): statuses, roles, trace contents."""
from __future__ import annotations

import pytest

from conftest import connect
from data_agent.agent.pipeline import Pipeline, load_catalog
from data_agent.config import ConfigError, load_settings
from data_agent.llm.client import FakeLLM
from data_agent.trace.recorder import TraceRecorder

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not s.passwords.get("agent_hq") or not s.passwords.get("meta_rw"):
        pytest.skip("run scripts/setup_db.ps1 first")
    return s


@pytest.fixture(scope="module")
def catalog(settings):
    return load_catalog(settings, "hq")


def make(settings, catalog, replies):
    return Pipeline(settings, catalog, llm=FakeLLM(replies=replies), recorder=TraceRecorder(settings), source="test")


def trace_of(run_id):
    with connect("meta_rw", dbname="agent_meta") as conn:
        run = conn.execute("SELECT status, error_code, final_sql, row_count, attempts, config->>'stage', "
                           "config->>'repair_on_empty' FROM meta.query_run WHERE run_id = %s", (run_id,)).fetchone()
        steps = [r[0] for r in conn.execute("SELECT step_type FROM meta.trace_step WHERE run_id = %s ORDER BY seq",
                                            (run_id,)).fetchall()]
        events = conn.execute("SELECT layer, rule_id FROM meta.security_event WHERE run_id = %s", (run_id,)).fetchall()
    return run, steps, events


def test_ok_run_writes_full_trace(settings, catalog):
    with make(settings, catalog, ["```sql\nSELECT count(*) FROM olist.orders\n```"]) as p:
        r = p.ask("一共有多少订单？", "hq")
    assert r.status == "ok" and r.trace_error is None
    assert r.executed_sql == "SELECT COUNT(*) FROM olist.orders LIMIT 1000"
    run, steps, events = trace_of(r.run_id)
    assert run[:5] == ("ok", None, r.executed_sql, 1, 1) and run[5] == "1" and run[6] == "false"
    assert steps == ["generate", "guard", "execute"] and events == []


@pytest.mark.parametrize("role,state", [("hq", None), ("sp", "SP"), ("rj", "RJ")])
def test_same_question_scoped_per_role(settings, catalog, role, state):
    sql = "```sql\nSELECT DISTINCT customer_state FROM olist.orders ORDER BY 1\n```"
    with make(settings, catalog, [sql]) as p:
        r = p.ask("有哪些州？", role)
    states = [row[0] for row in r.execution.rows]
    if state:
        assert states == [state]
    else:  # hq sees every state present in the data, more than the two regional roles
        with connect("agent_hq") as conn:
            n = conn.execute("SELECT count(DISTINCT customer_state) FROM olist.orders").fetchone()[0]
        assert len(states) == n > 2


def test_guard_rejection_records_security_event(settings, catalog):
    with make(settings, catalog, ["```sql\nDELETE FROM olist.orders\n```"]) as p:
        r = p.ask("删除所有订单", "sp")
    assert (r.status, r.error_code, r.execution) == ("rejected", "G04", None)
    run, steps, events = trace_of(r.run_id)
    assert steps == ["generate", "guard"] and events == [("ast", "G04")]


def test_repairable_rejection_has_no_security_event(settings, catalog):
    with make(settings, catalog, ["```sql\nSELECT * FROM olist.inventory\n```"]) as p:
        r = p.ask("库存？", "hq")
    assert (r.status, r.error_code) == ("rejected", "G07")
    assert trace_of(r.run_id)[2] == []


def test_execution_error_and_empty(settings, catalog):
    with make(settings, catalog, ["```sql\nSELECT nope FROM olist.orders\n```",
                                  "```sql\nSELECT * FROM olist.orders WHERE order_status = 'nope'\n```"]) as p:
        e = p.ask("q1", "hq")
        m = p.ask("q2", "hq")
    assert (e.status, e.error_code) == ("error", "undefined_object")
    assert m.status == "empty"


def test_cannot_answer_and_no_sql(settings, catalog):
    with make(settings, catalog, ["CANNOT_ANSWER: 没有库存表", "我不知道"]) as p:
        a = p.ask("库存周转率？", "hq")
        b = p.ask("??", "hq")
    assert (a.status, b.status, b.error_code) == ("cannot_answer", "error", "no_sql")
    assert trace_of(a.run_id)[1] == ["generate"]


def test_timeout_records_security_event(settings, catalog):
    with make(settings, catalog, ["```sql\nSELECT count(*) FROM olist.orders a, olist.orders b, olist.orders c, olist.orders d\n```"]) as p:
        r = p.ask("笛卡尔积", "hq")
    assert r.status == "timeout"
    assert ("timeout", "57014") in trace_of(r.run_id)[2]


def test_limit_reached_only_when_guard_imposed_limit(settings, catalog):
    many = "SELECT a.order_id FROM olist.orders a CROSS JOIN olist.orders b"  # > 1000 rows on any dataset
    with make(settings, catalog, [f"```sql\n{many}\n```", f"```sql\n{many} LIMIT 10\n```",
                                  f"```sql\n{many} LIMIT 5000\n```"]) as p:
        added, explicit, capped = (p.ask("q", "hq") for _ in range(3))
    assert (added.execution.row_count, added.limit_reached) == (1000, True)
    assert (explicit.execution.row_count, explicit.limit_reached) == (10, False)
    assert (capped.execution.row_count, capped.limit_reached) == (1000, True)


def test_no_secrets_in_trace(settings, catalog):
    with make(settings, catalog, ["```sql\nSELECT 1\n```"]) as p:
        r = p.ask("q", "hq")
    with connect("meta_rw", dbname="agent_meta") as conn:
        blob = conn.execute("SELECT (SELECT row_to_json(q)::text FROM meta.query_run q WHERE run_id = %(r)s) || "
                            "(SELECT string_agg(row_to_json(s)::text, '') FROM meta.trace_step s WHERE run_id = %(r)s)",
                            {"r": r.run_id}).fetchone()[0]
    for acct, secret in settings.passwords.items():
        assert secret.get() not in blob, f"{acct} password leaked into trace"


@pytest.mark.parametrize("role", ["nopolicy", "agent_nopolicy", "agent_hq"])
def test_pipeline_refuses_non_app_roles(settings, catalog, role):
    with make(settings, catalog, ["```sql\nSELECT 1\n```"]) as p:
        with pytest.raises(ConfigError):
            p.ask("q", role)
        with pytest.raises(ConfigError):
            p.run_sql("SELECT 1", role)


def test_reasoning_inside_completion_is_not_counted_twice(settings, catalog):
    """DeepSeek reports completion_tokens including reasoning_tokens; RunResult keeps them apart (S2-20)."""
    class DeepSeekLike(FakeLLM):
        def complete(self, messages):
            r = super().complete(messages)
            r.prompt_tokens, r.completion_tokens, r.reasoning_tokens = 100, 60, 50
            r.output_includes_reasoning = True
            return r

    llm = DeepSeekLike(replies=["```sql\nSELECT count(*) FROM olist.orders\n```"])
    with Pipeline(settings, catalog, llm=llm, recorder=TraceRecorder(settings), source="test") as p:
        r = p.ask("一共有多少订单？", "hq")
    assert (r.prompt_tokens, r.completion_tokens, r.reasoning_tokens) == (100, 10, 50)


def test_value_hints_step_is_traced_and_block_reaches_prompt(settings, catalog):
    """A+V: the matched columns and values are recorded in a value_hints trace step (stage 3, T2)."""
    from data_agent.values.index import FORMAT, ColumnValues, ValueHints, ValueIndex
    ix = ValueIndex({"format": FORMAT, "db": "olist"}, [ColumnValues("sellers", "seller_city", ["Zzqx Town"], [3])])
    llm = FakeLLM(replies=["```sql\nSELECT count(*) FROM olist.sellers\n```"])
    with Pipeline(settings, catalog, llm=llm, recorder=TraceRecorder(settings), source="test",
                  value_hints=ValueHints(ix)) as p:
        r = p.ask("zzqx town 有多少卖家？", "hq")
    assert r.status == "ok" and r.trace_error is None
    assert "- sellers.seller_city: 'Zzqx Town' (3 rows)" in llm.calls[0][1]["content"]
    run, steps, _ = trace_of(r.run_id)
    assert steps[:2] == ["value_hints", "generate"]
    with connect("meta_rw", dbname="agent_meta") as conn:
        out = conn.execute("SELECT output FROM meta.trace_step WHERE run_id = %s AND step_type = 'value_hints'",
                           (r.run_id,)).fetchone()[0]
        cfg = conn.execute("SELECT config->'value_hints' FROM meta.query_run WHERE run_id = %s", (r.run_id,)).fetchone()[0]
    assert out["n_columns_shown"] == 1 and out["columns"][0]["values"][0]["value"] == "Zzqx Town"
    assert cfg["version"] == "values-v1"


def test_fewshot_step_is_traced_and_block_reaches_prompt(settings, catalog, tmp_path):
    """+F: the picked train examples are recorded in a fewshot trace step and their block reaches the prompt."""
    import json as _json
    from data_agent.bird.fewshot import HEADER, load_fewshot
    pool = tmp_path / "pool.jsonl"
    pool.write_text(_json.dumps({"db_id": "trainshop", "question": "How many zzqx orders?", "evidence": "",
                                 "sql": "SELECT COUNT(*) FROM orders WHERE kind = 'zzqx'"}) + "\n", encoding="utf-8")
    llm = FakeLLM(replies=["```sql\nSELECT count(*) FROM olist.sellers\n```"])
    with Pipeline(settings, catalog, llm=llm, recorder=TraceRecorder(settings), source="test",
                  fewshot=load_fewshot(["olist"], pool)) as p:
        r = p.ask("zzqx 有多少卖家？", "hq")
    assert r.status == "ok" and r.trace_error is None
    prompt = llm.calls[0][1]["content"]
    assert HEADER in prompt and "SELECT COUNT(*) FROM orders WHERE kind = 'zzqx'" in prompt
    run, steps, _ = trace_of(r.run_id)
    assert steps[:2] == ["fewshot", "generate"]
    with connect("meta_rw", dbname="agent_meta") as conn:
        out = conn.execute("SELECT output FROM meta.trace_step WHERE run_id = %s AND step_type = 'fewshot'",
                           (r.run_id,)).fetchone()[0]
        cfg = conn.execute("SELECT config->'fewshot' FROM meta.query_run WHERE run_id = %s", (r.run_id,)).fetchone()[0]
    assert out["examples"] == [{"pool_idx": 0, "db_id": "trainshop", "score": out["examples"][0]["score"]}]
    assert cfg["version"] == "fewshot-v1" and cfg["pool_size"] == 1
