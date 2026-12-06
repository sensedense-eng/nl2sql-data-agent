"""BIRD mode of the agent pipeline with a FakeLLM (T7): bird_ro, bird_policy, English prompt, evidence,
full trace. No real LLM call. Needs the local import and semantic files (bird_full)."""
from __future__ import annotations

import pytest

from data_agent.bird import catalog
from data_agent.bird.data import load_items, tables_by_db
from data_agent.bird.policy import EVAL_LIMIT, TIMEOUT_MS
from data_agent.bird.run_ex import MemoryStore, bird_pipelines, pipeline_predictor, run
from data_agent.config import load_settings
from data_agent.db.executor import Executor
from data_agent.llm.client import LLMResponse

pytestmark = [pytest.mark.integration, pytest.mark.bird_full]


class FakeLLM:
    provider, model, temperature, thinking = "fake", "fake-model", 0.0, "off"

    def __init__(self, replies):
        self.replies, self.seen = replies, []

    def complete(self, messages):
        self.seen.append(messages)
        user = messages[1]["content"]
        text = next(v for k, v in self.replies.items() if k in user)
        return LLMResponse(text, "fake-model", "fake-model", "off", provider="fake", prompt_tokens=100,
                           completion_tokens=10)


class Recorder:
    def __init__(self):
        self.runs = []

    def flush(self, run):
        self.runs.append(run)
        return None


@pytest.fixture(scope="module")
def setup():
    s = load_settings()
    tables = tables_by_db()
    items, _ = load_items()
    try:
        cats = {db: catalog.load(db, tables[db]) for db in tables}
    except FileNotFoundError as e:
        pytest.fail(str(e))
    return s, tables, {it.question_id: it for it in items}, cats


def test_pipeline_bird_mode(setup):
    s, tables, items, cats = setup
    # item 21 has evidence; gold of item 3 is answered with its own gold; item 28 gets an off-db table;
    # item 30 gets no SQL
    chosen = [items[3], items[21], items[28], items[30]]
    replies = {items[3].question: f"```sql\n{items[3].gold_sql}\n```",
               items[21].question: f"```sql\n{items[21].gold_sql}\n```",
               items[28].question: "```sql\nSELECT * FROM bird.superhero\n```",
               items[30].question: "CANNOT_ANSWER: no idea"}
    llm, rec, store = FakeLLM(replies), Recorder(), MemoryStore()
    with Executor.for_bird(s, max_rows=EVAL_LIMIT, timeout_ms=TIMEOUT_MS) as ex:
        pipes = bird_pipelines(s, llm, rec, ex, tables, cats)
        rid, m = run(chosen, "pipeline", ex, pipeline_predictor(pipes), store, config_name="A", config={},
                     subset_spec={}, dataset="d", sha="s")
    by = {r["item_id"]: r for r in store.runs[rid]["items"]}
    assert by["3"]["correct"] and by["21"]["correct"]
    assert items[28].db_id != "superhero"
    assert by["28"]["blocked_by"] == "guard" and by["28"]["rule_id"] == "G07"   # another db's table
    assert by["30"]["blocked_by"] == "generation" and by["30"]["rule_id"] == "cannot_answer"
    assert m["n"] == 4 and by["3"]["tokens"] == 110 and by["3"]["run_id"] == rec.runs[0].run_id

    # prompt: English, the item's own schema, evidence only when present
    msgs = {m_[1]["content"].split("<<<QUESTION\n")[1].split("\nQUESTION>>>")[0]: m_ for m_ in llm.seen}
    m21 = msgs[items[21].question][1]["content"]
    assert items[21].evidence and items[21].evidence.strip() in m21
    own = cats[items[21].db_id].render()
    assert own in m21 and all(f"CREATE TABLE bird.{t.sql_name} (" not in m21
                              for db, c in cats.items() if db != items[21].db_id for t in c.tables.values())
    assert msgs[items[21].question][0]["content"].startswith("You are a PostgreSQL")

    # trace: config says bird_ro / bird / bird-gen-v1; steps generate -> guard -> execute
    t = rec.runs[0]
    assert t.eval_run_id == rid and t.role == "bird" and t.source == "eval"
    assert t.config["prompt_version"] == "bird-gen-v1" and t.config["account"] == "bird_ro"
    assert t.config["database"] == "bird" and t.config["max_limit"] == EVAL_LIMIT
    assert t.config["statement_timeout_ms"] == TIMEOUT_MS
    assert [st.step_type for st in t.steps] == ["generate", "guard", "execute"]
