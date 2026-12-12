"""Stage 4 U3: result cache against the real meta and olist databases (no LLM).

Each test puts a fresh literal into its SQL so entries left by earlier runs (TTL 10 minutes) never match.
"""
from __future__ import annotations

import uuid

import psycopg
import pytest

from data_agent.cache.result_cache import BUMP_SQL, ResultCache
from data_agent.config import load_settings
from data_agent.service.core import Service

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not all(s.passwords.get(a) for a in ("agent_sp", "agent_hq", "meta_rw")):
        pytest.skip("run scripts/setup_db.ps1 first")
    return s


@pytest.fixture(scope="module")
def cache(settings):
    c = ResultCache(settings, ttl_s=600)
    yield c
    c.close()


@pytest.fixture(scope="module")
def svc(settings, cache):
    s = Service(settings, source="api", llm=None, roles=("hq", "sp"), cache=cache)
    yield s
    s.close()


def nonce() -> str:
    return uuid.uuid4().hex


def by_state(n: str) -> str:
    return f"SELECT customer_state, count(*) AS n FROM olist.orders WHERE '{n}' <> '' GROUP BY 1 ORDER BY 1"


def meta(settings):
    return psycopg.connect(host=settings.pg_host, port=settings.pg_port, dbname="agent_meta", user="meta_rw",
                           password=settings.password("meta_rw").get(), autocommit=True)


def test_sp_and_hq_never_share_an_entry(svc, settings):
    q = by_state(nonce())
    hq1 = svc.run_sql(q, "hq")
    sp1 = svc.run_sql(q, "sp")
    assert not hq1.cache_hit and not sp1.cache_hit          # sp does not read what hq stored
    assert {r[0] for r in sp1.execution.rows} == {"SP"}
    assert len(hq1.execution.rows) > 1
    hq2, sp2 = svc.run_sql(q, "hq"), svc.run_sql(q, "sp")
    assert hq2.cache_hit and sp2.cache_hit
    assert hq2.execution.rows == hq1.execution.rows and sp2.execution.rows == sp1.execution.rows
    with meta(settings) as c:
        owners = {r[0] for r in c.execute("SELECT role FROM meta.query_cache WHERE normalized_sql = %s",
                                          (sp1.executed_sql,))}
    assert owners == {"agent_hq", "agent_sp"}                # keyed by login account, not role name


def test_rewritten_spelling_hits_the_same_entry(svc):
    n = nonce()
    a = svc.run_sql(by_state(n), "sp")
    b = svc.run_sql(f"select customer_state ,  COUNT(*) as n  -- comment\n from olist.orders "
                    f"/* c */ where '{n}' <> '' group by 1 order by 1", "sp")
    assert not a.cache_hit and b.cache_hit
    assert a.executed_sql == b.executed_sql and b.execution.rows == a.execution.rows
    # not normalized by the guard (documented): a different alias, and unquoted identifier case, which the
    # guard keeps as written although PostgreSQL folds it
    c = svc.run_sql(by_state(n).replace("AS n", "AS orders"), "sp")
    d = svc.run_sql(by_state(n).replace("olist.orders", "OLIST.orders"), "sp")
    assert not c.cache_hit and not d.cache_hit and d.execution.rows == a.execution.rows


def test_expired_entry_is_not_used(settings):
    short = ResultCache(settings, ttl_s=0)
    s = Service(settings, source="api", llm=None, roles=("sp",), cache=short)
    try:
        q = by_state(nonce())
        assert not s.run_sql(q, "sp").cache_hit
        assert not s.run_sql(q, "sp").cache_hit              # stored with expires_at = now(): already expired
    finally:
        s.close()
        short.close()


def test_expiry_by_time(svc, settings):
    q = by_state(nonce())
    first = svc.run_sql(q, "sp")
    assert svc.run_sql(q, "sp").cache_hit
    with meta(settings) as c:
        c.execute("UPDATE meta.query_cache SET expires_at = now() - interval '1 second' WHERE normalized_sql = %s",
                  (first.executed_sql,))
    again = svc.run_sql(q, "sp")
    assert not again.cache_hit and again.execution.rows == first.execution.rows


def test_data_version_change_invalidates(svc, settings):
    q = by_state(nonce())
    svc.run_sql(q, "sp")
    assert svc.run_sql(q, "sp").cache_hit
    with meta(settings) as c:
        c.execute(BUMP_SQL, ("olist",))
    assert not svc.run_sql(q, "sp").cache_hit


def test_failures_and_rejections_are_not_cached(svc, settings):
    n = nonce()
    rejected = f"DELETE FROM olist.orders WHERE '{n}' <> ''"
    assert svc.run_sql(rejected, "sp").status == "rejected"
    error = f"SELECT no_such_column FROM olist.orders WHERE '{n}' <> ''"
    assert svc.run_sql(error, "sp").status == "error"
    assert not svc.run_sql(error, "sp").cache_hit
    with meta(settings) as c:
        assert c.execute("SELECT count(*) FROM meta.query_cache WHERE normalized_sql LIKE %s",
                         (f"%{n}%",)).fetchone()[0] == 0


def test_hit_is_recorded_in_trace_and_run(svc, settings):
    q = by_state(nonce())
    svc.run_sql(q, "sp")
    r = svc.run_sql(q, "sp")
    assert r.cache_hit
    with meta(settings) as c:
        hit, = c.execute("SELECT cache_hit FROM meta.query_run WHERE run_id = %s", (r.run_id,)).fetchone()
        out, = c.execute("SELECT output FROM meta.trace_step WHERE run_id = %s AND step_type = 'execute'",
                         (r.run_id,)).fetchone()
    assert hit is True and out["cached"] is True
    assert r.run_id and svc.pipelines["sp"].config_snapshot()["cache"]["ttl_s"] == 600


def test_cache_is_off_by_default(settings):
    s = Service(settings, source="cli", llm=None, roles=("sp",))
    try:
        assert s.pipelines["sp"].config_snapshot()["cache"] is False
        r = s.run_sql(by_state(nonce()), "sp")
        assert not r.cache_hit
    finally:
        s.close()
