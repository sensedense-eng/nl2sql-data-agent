"""Cancelling a running job terminates its query in the database (S4-21). Scripted LLM, real databases."""
from __future__ import annotations

import dataclasses
import threading
import time
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import connect
from data_agent.config import Secret, load_settings
from data_agent.db.cancel import CancelToken
from data_agent.db.executor import Executor
from data_agent.db.pool import Pools
from data_agent.jobs.queue import JobQueue
from data_agent.jobs.worker import Worker
from data_agent.llm.client import LLMResponse
from data_agent.service.api import create_app
from data_agent.service.core import Service

pytestmark = pytest.mark.integration

TOKEN = "tok-sp-" + "c" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}
TIMEOUT_MS = 60_000        # without the cancel request the query would run this long
MARK = f"cancel_probe_{uuid.uuid4().hex[:8]}"     # only this test run's statements are counted
SLOW = f"SELECT count(*) AS {MARK} FROM olist.geolocation a, olist.geolocation b, olist.geolocation c, olist.geolocation d"


class OneQueryLLM:
    model, provider, thinking, temperature = "scripted", "fake", "n/a", None

    def __init__(self):
        self.calls = 0
        self.hold: threading.Event | None = None      # when set, the model "thinks" until the event
        self.entered = threading.Event()

    def complete(self, messages):
        self.calls += 1
        self.entered.set()
        if self.hold is not None:
            assert self.hold.wait(30)
        return LLMResponse(text=f"```sql\n{SLOW}\n```", request_model="s", response_model="s", thinking="n/a",
                           provider="fake", prompt_tokens=1, completion_tokens=1, finish_reason="stop")


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not all(s.passwords.get(a) for a in ("agent_hq", "agent_sp", "agent_rj", "meta_rw")):
        pytest.skip("run scripts/setup_db.ps1 first")
    return dataclasses.replace(s, statement_timeout_ms=TIMEOUT_MS, api_tokens={"sp": Secret(TOKEN)},
                               service={**s.service, "API_RATE_PER_MIN": "1000"})


@pytest.fixture
def env(settings):
    llm = OneQueryLLM()
    svc = Service(settings, source="api", llm=llm, roles=("sp",))
    q = JobQueue(settings, queue=f"test-{uuid.uuid4().hex[:12]}")
    with TestClient(create_app(svc, queue=q)) as client:
        yield client, svc, q, llm
        with connect("agent_sp") as c:       # after a failed test: do not leave the query running
            c.execute("SELECT pg_cancel_backend(pid) FROM pg_stat_activity WHERE query LIKE %s AND pid <> pg_backend_pid()",
                      (f"%{MARK}%",))
    q.close()
    svc.close()


def active(role="agent_sp") -> int:
    with connect(role) as c:       # a role sees the statements of its own sessions
        return c.execute("SELECT count(*) FROM pg_stat_activity WHERE state = 'active' AND query LIKE %s "
                         "AND backend_type = 'client backend' "      # not its parallel workers
                         "AND pid <> pg_backend_pid()", (f"%{MARK}%",)).fetchone()[0]


def wait_for(cond, s=15.0):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def start(client, svc, q):
    job_id = client.post("/jobs", json={"question": "慢查询"}, headers=AUTH).json()["job_id"]
    t = threading.Thread(target=Worker(svc, q).run_once)
    t.start()
    return job_id, t


def run_status(settings, llm_question="慢查询"):
    with psycopg.connect(host=settings.pg_host, port=settings.pg_port, dbname="agent_meta", user="meta_rw",
                         password=settings.password("meta_rw").get()) as c:
        return c.execute("SELECT status, error_code FROM meta.query_run WHERE question = %s "
                         "ORDER BY created_at DESC LIMIT 1", (llm_question,)).fetchone()


def test_cancelling_a_running_job_stops_the_query_in_the_database(settings, env):
    client, svc, q, llm = env
    job_id, t = start(client, svc, q)
    assert wait_for(lambda: active() == 1), "the slow query never started"
    r = client.post(f"/jobs/{job_id}/cancel", headers=AUTH).json()
    assert r["status"] == "running" and r["cancel_requested"]
    t0 = time.monotonic()
    assert wait_for(lambda: active() == 0, 10), "the query is still running after the cancellation"
    t.join(timeout=10)
    assert not t.is_alive() and time.monotonic() - t0 < 10 < TIMEOUT_MS / 1000
    got = client.get(f"/jobs/{job_id}", headers=AUTH).json()
    assert got["status"] == "cancelled" and got["result"] is None
    assert run_status(settings) == ("cancelled", "cancelled")
    assert llm.calls == 1                                   # no repair and no conclusion afterwards
    assert svc.run_sql("SELECT count(*) AS n FROM olist.orders", "sp").status == "ok"     # the pool still works


def test_cancelling_during_the_model_call_never_starts_the_query(settings, env):
    client, svc, q, llm = env
    llm.hold = threading.Event()
    job_id, t = start(client, svc, q)
    assert llm.entered.wait(15)
    client.post(f"/jobs/{job_id}/cancel", headers=AUTH)
    time.sleep(1.5)                                         # the watcher polls every 0.5 s
    llm.hold.set()
    t.join(timeout=10)
    assert not t.is_alive() and active() == 0
    assert client.get(f"/jobs/{job_id}", headers=AUTH).json()["status"] == "cancelled"
    assert run_status(settings) == ("cancelled", "cancelled")


def test_cancel_never_hits_the_next_query_on_the_same_connection(settings):
    """One pooled connection, cancels fired at random moments: every query without a cancelled token succeeds."""
    with Pools(settings, max_size=1) as pools:
        ex = Executor.for_role(settings, "sp", pools=pools)
        for i in range(30):
            token = CancelToken()
            timer = threading.Timer(0.001 * i, token.cancel)
            timer.start()
            r = ex.run("SELECT count(*) FROM olist.order_items", cancel=token)
            assert r.ok or r.error_class == "cancelled"
            timer.join()
            after = ex.run("SELECT count(*) FROM olist.orders")
            assert after.ok, after.error_message


def test_server_timeout_is_still_a_timeout(settings):
    with Executor.for_role(settings, "sp") as ex:
        r = ex.run(SLOW, timeout_ms=300, cancel=CancelToken())
        assert (r.ok, r.error_class, r.error_layer) == (False, "timeout", "timeout")
