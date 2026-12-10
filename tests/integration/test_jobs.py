"""Async jobs (design §4 test_jobs.py): status flow, crash recovery, SKIP LOCKED, cancellation, visibility.

Real meta and olist databases, a scripted LLM (no LLM calls). Each test uses its own queue name, so jobs left in
meta.job by earlier runs or by the real worker are never claimed here.
"""
from __future__ import annotations

import dataclasses
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from fastapi.testclient import TestClient

from data_agent.config import Secret, load_settings
from data_agent.jobs.queue import JobQueue
from data_agent.jobs.worker import Worker
from data_agent.llm.client import LLMResponse
from data_agent.service.api import create_app
from data_agent.service.core import Service

pytestmark = pytest.mark.integration

TOKENS = {"hq": "tok-hq-" + "d" * 32, "sp": "tok-sp-" + "e" * 32, "rj": "tok-rj-" + "f" * 32}
COUNT_SQL = "```sql\nSELECT count(*) AS order_count FROM olist.orders\n```"


class ScriptedLLM:
    model, provider, thinking, temperature = "scripted", "fake", "n/a", None

    def __init__(self):
        self.calls = 0
        self._lock = threading.Lock()

    def complete(self, messages):
        with self._lock:
            self.calls += 1
        user = messages[-1]["content"]
        if "<<<DATA" in user:
            text = "结果见表格。"
        elif "爆炸" in user:
            raise RuntimeError("boom: internal detail that must not reach callers")
        else:
            text = COUNT_SQL if "订单" in user else "CANNOT_ANSWER"
        return LLMResponse(text=text, request_model=self.model, response_model=self.model, thinking="n/a",
                           provider="fake", prompt_tokens=10, completion_tokens=5, latency_ms=1,
                           finish_reason="stop")


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not all(s.passwords.get(a) for a in ("agent_hq", "agent_sp", "agent_rj", "meta_rw")):
        pytest.skip("run scripts/setup_db.ps1 first")
    return dataclasses.replace(s, api_tokens={r: Secret(t) for r, t in TOKENS.items()},
                               service={**s.service, "API_RATE_PER_MIN": "1000", "JOB_LEASE_S": "300",
                                        "JOB_MAX_QUEUED": "20"})


@pytest.fixture(scope="module")
def service(settings):
    svc = Service(settings, source="api", llm=ScriptedLLM())
    yield svc
    svc.close()


@pytest.fixture
def queue(settings):
    q = JobQueue(settings, queue=f"test-{uuid.uuid4().hex[:12]}")
    yield q
    q.close()


@pytest.fixture
def client(service, queue):
    with TestClient(create_app(service, queue=queue)) as c:
        yield c


def auth(role):
    return {"Authorization": f"Bearer {TOKENS[role]}"}


def meta(settings):
    return psycopg.connect(host=settings.pg_host, port=settings.pg_port, dbname="agent_meta", user="meta_rw",
                           password=settings.password("meta_rw").get(), autocommit=True)


def expire_lease(settings, job_id):
    with meta(settings) as c:
        c.execute("UPDATE meta.job SET lease_until = now() - interval '1 second' WHERE job_id = %s", (job_id,))


def test_status_flow_through_the_api(client, service, queue):
    r = client.post("/jobs", json={"question": "订单一共有多少？"}, headers=auth("sp"))
    assert r.status_code == 202 and r.json()["status"] == "queued"
    job_id = r.json()["job_id"]
    assert client.get(f"/jobs/{job_id}", headers=auth("sp")).json()["status"] == "queued"
    assert Worker(service, queue).run_once()
    body = client.get(f"/jobs/{job_id}", headers=auth("sp")).json()
    assert body["status"] == "done" and body["http_status"] == 200 and body["attempts"] == 1
    res = body["result"]
    assert res["status"] == "ok" and res["columns"] == ["order_count"] and res["run_id"]
    # same body as POST /query, and the run is visible like any API run
    direct = client.post("/query", json={"question": "订单一共有多少？"}, headers=auth("sp")).json()
    assert set(res) == set(direct) and res["rows"] == direct["rows"]
    assert client.get(f"/runs/{res['run_id']}", headers=auth("sp")).status_code == 200
    assert not Worker(service, queue).run_once()             # nothing left


def test_other_roles_and_sources_get_404(client, queue):
    job_id = client.post("/jobs", json={"question": "订单一共有多少？"}, headers=auth("hq")).json()["job_id"]
    assert client.get(f"/jobs/{job_id}", headers=auth("sp")).status_code == 404
    assert client.post(f"/jobs/{job_id}/cancel", headers=auth("rj")).status_code == 404
    assert client.get(f"/jobs/{uuid.uuid4()}", headers=auth("hq")).status_code == 404
    assert queue.get(uuid.UUID(job_id), "hq", "mcp") is None    # same role, other source
    assert client.get(f"/jobs/{job_id}", headers=auth("hq")).json()["status"] == "queued"  # cancel was refused
    assert client.get(f"/jobs/{job_id}").status_code == 401


def test_crashed_worker_job_is_claimed_again_and_the_late_worker_is_fenced(settings, service, queue):
    job_id = queue.enqueue("sp", "api", "订单一共有多少？")
    crashed = Worker(service, queue, worker_id="crashed")
    job = queue.claim(crashed.worker_id)                    # claimed, then the worker "dies"
    assert job.job_id == job_id and job.attempts == 1
    assert queue.claim("other") is None                     # the lease still holds
    expire_lease(settings, job_id)
    rescuer = Worker(service, queue, worker_id="rescuer")
    assert rescuer.run_once()
    got = queue.get(job_id, "sp", "api")
    assert got["status"] == "done" and got["attempts"] == 2
    assert not crashed.handle(job)                          # coming back late changes nothing
    assert queue.get(job_id, "sp", "api")["result"] == got["result"]


def test_job_fails_after_max_attempts(settings, queue):
    job_id = queue.enqueue("sp", "api", "订单一共有多少？")
    for i in range(3):
        assert queue.claim(f"w{i}").attempts == i + 1
        expire_lease(settings, job_id)
    assert queue.claim("w3") is None
    got = queue.get(job_id, "sp", "api")
    assert got["status"] == "failed" and got["error"] == "worker_lost" and got["attempts"] == 3


def test_skip_locked_hands_each_job_to_one_worker(queue):
    ids = {queue.enqueue("rj", "api", f"订单 {i}") for i in range(12)}
    claimed, lock = [], threading.Lock()

    def take(w):
        while (job := queue.claim(f"w{w}")) is not None:
            with lock:
                claimed.append(job.job_id)

    with ThreadPoolExecutor(max_workers=4) as tp:
        list(tp.map(take, range(4)))
    assert len(claimed) == 12 and set(claimed) == ids


def test_cancel_queued_and_running(client, service, queue):
    a = client.post("/jobs", json={"question": "订单一共有多少？"}, headers=auth("sp")).json()["job_id"]
    r = client.post(f"/jobs/{a}/cancel", headers=auth("sp")).json()
    assert r["status"] == "cancelled" and not r["cancel_requested"]
    assert not Worker(service, queue).run_once()            # a cancelled job is never run

    b = client.post("/jobs", json={"question": "订单一共有多少？"}, headers=auth("sp")).json()["job_id"]
    w = Worker(service, queue)
    job = queue.claim(w.worker_id)
    r = client.post(f"/jobs/{b}/cancel", headers=auth("sp")).json()
    assert r["status"] == "running" and r["cancel_requested"]
    assert w.handle(job)
    got = client.get(f"/jobs/{b}", headers=auth("sp")).json()
    assert got["status"] == "cancelled" and got["result"] is None
    # cancelling a finished job changes nothing
    assert client.post(f"/jobs/{b}/cancel", headers=auth("sp")).json()["status"] == "cancelled"


def test_worker_exception_fails_with_a_fixed_code(client, service, queue):
    job_id = client.post("/jobs", json={"question": "爆炸"}, headers=auth("sp")).json()["job_id"]
    assert Worker(service, queue).run_once()
    got = client.get(f"/jobs/{job_id}", headers=auth("sp"))
    assert got.json()["status"] == "failed" and got.json()["error"] == "internal" and got.json()["result"] is None
    assert "boom" not in got.text and "internal detail" not in got.text


def test_queue_limit_per_role(settings, service):
    small = JobQueue(dataclasses.replace(settings, service={**settings.service, "JOB_MAX_QUEUED": "2"}),
                     queue=f"test-{uuid.uuid4().hex[:12]}")
    try:
        with TestClient(create_app(service, queue=small)) as c:
            codes = [c.post("/jobs", json={"question": "订单"}, headers=auth("sp")).status_code for _ in range(3)]
            assert codes == [202, 202, 429]
            assert c.post("/jobs", json={"question": "订单"}, headers=auth("rj")).status_code == 202
    finally:
        small.close()


def test_body_validation_matches_query(client):
    assert client.post("/jobs", json={"question": ""}, headers=auth("sp")).status_code == 422
    assert client.post("/jobs", json={"question": "订单", "role": "hq"}, headers=auth("sp")).status_code == 422
