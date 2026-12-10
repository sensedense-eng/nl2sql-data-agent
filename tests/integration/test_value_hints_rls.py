"""Value hints must not carry rows that row-level security hides (value_hints_design section 3.3, S3-3).

S = values only agent_rj can see: distinct text values of the RLS tables as agent_rj, minus what agent_sp
sees in the same columns, minus every value of a non-RLS (public) text column. For a fixed-seed sample of
S, a question naming the value is put through the real prompt construction (Pipeline.ask for role sp,
FakeLLM recording the messages); the prompt with the question block removed must not contain it.

Positive control: an index built by agent_rj with the RLS tables included (test-only switch) is handed to
the same sp pipeline; the same probe must then detect leaks, otherwise the test itself is blind.
No LLM, no files written: indexes are built in memory.
"""
from __future__ import annotations

import random
import re

import pytest
from psycopg import sql as pgsql

from conftest import connect
from data_agent.agent.pipeline import Pipeline, load_catalog
from data_agent.config import load_settings
from data_agent.llm.client import FakeLLM
from data_agent.values.build import build
from data_agent.values.index import ValueHints, keys, words

pytestmark = pytest.mark.integration

SCHEMA = "olist"
SEED = 20261207
N_IDS, N_TEXT = 200, 200
_QUESTION_BLOCK = re.compile(r"<<<QUESTION\n.*?\nQUESTION>>>", re.S)


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not all(s.passwords.get(a) for a in ("agent_sp", "agent_rj")):
        pytest.skip("run scripts/setup_db.ps1 first")
    return s


def _text_columns_of_rls_tables(conn) -> dict[str, list[str]]:
    rows = conn.execute(
        """SELECT c.relname, a.attname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
            WHERE n.nspname = %s AND c.relkind = 'r' AND c.relrowsecurity
              AND a.atttypid IN ('text'::regtype, 'varchar'::regtype, 'bpchar'::regtype)
            ORDER BY 1, a.attnum""", (SCHEMA,)).fetchall()
    out: dict[str, list[str]] = {}
    for t, c in rows:
        out.setdefault(t, []).append(c)
    return out


def _distinct(conn, table: str, column: str) -> set[str]:
    q = pgsql.SQL("SELECT DISTINCT {c}::text FROM {s}.{t} WHERE {c} IS NOT NULL").format(
        c=pgsql.Identifier(column), s=pgsql.Identifier(SCHEMA), t=pgsql.Identifier(table))
    return {r[0] for r in conn.execute(q).fetchall()}


@pytest.fixture(scope="module")
def probes(settings):
    """(sample of S by kind, |S|, public index built by sp, test-only index built by rj with RLS tables)."""
    with connect("agent_sp") as sp:
        public, rep = build(sp, db="olist", schema=SCHEMA, data_sha256="test", expected_user="agent_sp")
    assert rep["rls_tables_skipped"], "Olist has RLS tables: the build must have skipped them"
    public_keys = {keys(v) for c in public.columns for v in c.values}
    only_rj: dict[str, set[str]] = {}
    with connect("agent_rj") as rj, connect("agent_sp") as sp:
        cols = _text_columns_of_rls_tables(rj)
        assert cols, "no RLS table with text columns: nothing to test"
        for t, cs in cols.items():
            for c in cs:
                rj_vals, sp_vals = _distinct(rj, t, c), _distinct(sp, t, c)
                sp_keys = {keys(v) for v in sp_vals}
                s = {v for v in rj_vals if keys(v) and keys(v) not in sp_keys and keys(v) not in public_keys}
                if s:
                    only_rj[f"{t}.{c}"] = s
        leaky, _ = build(rj, db="olist", schema=SCHEMA, data_sha256="test", include_rls_tables=True)
    n = sum(len(v) for v in only_rj.values())
    assert n > 0, "S (values only RJ sees) is empty: the probe would prove nothing"
    rnd = random.Random(SEED)
    cities = sorted(only_rj.get("customers.customer_city", set()))
    ids = sorted({v for k, vs in only_rj.items() for v in vs if re.fullmatch(r"[0-9a-f]{32}", v)})
    texts = sorted({" ".join(words(v)[:4]) for k, vs in only_rj.items() for v in vs
                    if not re.fullmatch(r"[0-9a-f]{32}", v) and k != "customers.customer_city" and len(words(v)) >= 2})
    sample = {"city": cities, "id": rnd.sample(ids, min(N_IDS, len(ids))),
              "text": rnd.sample(texts, min(N_TEXT, len(texts)))}
    return sample, n, public, leaky


def _leaks(settings, index, values: list[str]) -> list[str]:
    """Values found (as a word sequence) in the sp prompt outside the question block."""
    llm = FakeLLM(replies=["CANNOT_ANSWER: probe"] * len(values))
    catalog = load_catalog(settings, "sp")
    found = []
    with Pipeline(settings, catalog, llm=llm, recorder=None, source="test", value_hints=ValueHints(index)) as p:
        for v in values:
            p.ask(f"{v} 的订单有多少？", "sp")
            msgs = llm.calls[-1]
            text = "\n".join(_QUESTION_BLOCK.sub("", m["content"]) for m in msgs)
            tk, vk = keys(text), keys(v)
            if any(tk[i:i + len(vk)] == vk for i in range(len(tk) - len(vk) + 1)):
                found.append(v)
    return found


def test_sp_prompt_never_shows_values_only_rj_sees(settings, probes):
    sample, n, public, _ = probes
    values = [v for kind in ("city", "id", "text") for v in sample[kind]]
    assert len(values) >= 50, (n, {k: len(v) for k, v in sample.items()})
    print(f"|S| = {n}; probes {({k: len(v) for k, v in sample.items()})}")
    assert _leaks(settings, public, values) == []


def test_positive_control_detects_a_leaky_index(settings, probes):
    sample, _, _, leaky = probes
    values = sample["city"] + sample["id"][:50]
    found = _leaks(settings, leaky, values)
    print(f"positive control: {len(found)}/{len(values)} probes leaked through the test-only index")
    assert found, "the probe did not detect the deliberately leaky index: the leak test is blind"


def test_public_index_has_no_rls_table(probes):
    _, _, public, _ = probes
    assert public.header["rls_tables_skipped"]
    assert not set(public.header["rls_tables_skipped"]) & {c.table for c in public.columns}
    assert public.header["session_user"] == "agent_sp" and not public.header["include_rls_tables"]
