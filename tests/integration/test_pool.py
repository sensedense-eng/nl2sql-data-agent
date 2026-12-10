"""Stage 4 U2 (F6): connection pools per (database, account) do not cross roles, survive prepare=True
reuse after reset, keep read-only, and report a busy pool instead of waiting forever."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from data_agent.agent.pipeline import Pipeline, load_catalog
from data_agent.config import load_settings
from data_agent.db.executor import Executor
from data_agent.db.pool import Pools

pytestmark = pytest.mark.integration

ROLES = {"hq": "agent_hq", "sp": "agent_sp", "rj": "agent_rj"}
PROBE = "SELECT session_user, (SELECT count(*) FROM olist.orders) AS n"


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not all(s.passwords.get(a) for a in ROLES.values()):
        pytest.skip("run scripts/setup_db.ps1 first")
    return s


@pytest.fixture(scope="module")
def expected(settings):
    """Orders visible to each role, measured with private connections (no pool)."""
    out = {}
    for role in ROLES:
        with Executor.for_role(settings, role) as ex:
            r = ex.run(PROBE)
            assert r.ok, r.error_message
            out[role] = r.rows[0]
    assert len({v[1] for v in out.values()}) == 3, "the three roles must see different row counts"
    return out


@pytest.mark.parametrize("size", [1, 4])
def test_concurrent_roles_never_share_connections(settings, expected, size):
    """Three roles x many threads through pools of size 1 (forced reuse) and 4: every result carries
    the session_user and the RLS row count of its own role."""
    with Pools(settings, max_size=size, get_timeout_s=30) as pools:
        execs = {role: Executor.for_role(settings, role, pools=pools) for role in ROLES}
        jobs = [role for _ in range(20) for role in ROLES]

        def work(role):
            r = execs[role].run(PROBE)
            return role, r

        with ThreadPoolExecutor(max_workers=9) as tp:
            results = list(tp.map(work, jobs))
        assert len(results) == 60
        for role, r in results:
            assert r.ok, (role, r.error_class, r.error_message)
            assert r.rows[0] == expected[role], (role, r.rows[0])
        assert pools.keys() == [("olist", a) for a in sorted(ROLES.values())]


def test_prepare_true_reuse_after_reset_on_one_connection(settings):
    """S4-6: pool size 1, the same connection lent and returned 25 times (reset = DISCARD ALL each time),
    every query with prepare=True succeeds and every transaction is still read-only."""
    with Pools(settings, max_size=1) as pools:
        pool = pools.get("agent_sp", "olist")
        ex = Executor.for_role(settings, "sp", pools=pools)
        pids = set()
        for i in range(25):
            for q in ("SELECT current_setting('transaction_read_only') AS ro, pg_backend_pid() AS pid",
                      f"SELECT {i} AS i, count(*) FROM olist.orders"):
                r = ex.run(q)            # Executor.run executes with prepare=True
                assert r.ok, (i, q, r.error_class, r.error_message)
                if "transaction_read_only" in q:
                    assert r.rows[0][0] == "on", i
                    pids.add(r.rows[0][1])
            with pool.connection() as conn:   # also directly: prepared statement + read-only on the same conn
                row = conn.execute("SELECT current_setting('transaction_read_only'), %s::int",
                                   (i,), prepare=True).fetchone()
                assert row == ("on", i)
        assert len(pids) == 1, "pool size 1 must reuse a single backend"


def test_session_settings_do_not_survive_return(settings):
    """A session-level SET (impossible through the guard, but possible on a raw connection) is cleared
    by DISCARD ALL before the next borrower gets the connection."""
    with Pools(settings, max_size=1) as pools:
        pool = pools.get("agent_hq", "olist")
        with pool.connection() as conn:
            conn.autocommit = True
            conn.execute("SET statement_timeout = 1234")
            conn.execute("SET application_name = 'leftover'")
            conn.autocommit = False
        with pool.connection() as conn:
            assert conn.execute("SHOW statement_timeout").fetchone()[0] != "1234ms"
            assert conn.execute("SHOW application_name").fetchone()[0] == "data_agent"
            assert conn.read_only
            conn.rollback()


def test_timeout_then_connection_still_usable(settings):
    # three-way cross join: slow on the full data and on the CI fixture (756 rows -> 4.3e8 combinations)
    with Pools(settings, max_size=1) as pools:
        ex = Executor(settings, "agent_hq", settings.password("agent_hq"), timeout_ms=200,
                      pool=pools.get("agent_hq", "olist"))
        r = ex.run("SELECT count(*) FROM olist.geolocation a, olist.geolocation b, olist.geolocation c")
        assert not r.ok and r.error_class == "timeout"
        r = ex.run(PROBE)
        assert r.ok and r.rows[0][0] == "agent_hq"


def test_busy_pool_reports_busy(settings):
    with Pools(settings, max_size=1, get_timeout_s=0.5) as pools:
        pool = pools.get("agent_rj", "olist")
        ex = Executor.for_role(settings, "rj", pools=pools)
        with pool.connection():           # hold the only connection
            r = ex.run(PROBE)
        assert not r.ok and r.error_class == "busy"
        assert ex.run(PROBE).ok


def test_wrong_account_connection_is_refused(settings):
    """The hand-out check compares session_user with the pool's account."""
    from data_agent.db.pool import _checker, PoolIdentityError
    with Pools(settings, max_size=1) as pools:
        with pools.get("agent_sp", "olist").connection() as conn:
            with pytest.raises(PoolIdentityError):
                _checker("agent_hq")(conn)


def test_pipeline_with_pools_is_thread_safe(settings, expected):
    """One Pipeline shared by threads of different roles (run_sql path, no LLM, no trace)."""
    catalog = load_catalog(settings, "hq")
    with Pools(settings, max_size=2) as pools:
        pipe = Pipeline(settings, catalog, pools=pools)
        errors: list[str] = []

        def work(role):
            for _ in range(10):
                r = pipe.run_sql("SELECT count(*) AS n FROM olist.orders", role)
                if r.status != "ok" or r.execution.rows[0][0] != expected[role][1]:
                    errors.append(f"{role}: {r.status} {r.execution and r.execution.rows}")

        threads = [threading.Thread(target=work, args=(role,)) for role in ROLES for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, errors[:5]
