"""Stage 4 U4: the HTTP API end to end on the real database, with a scripted LLM (no LLM calls)."""
from __future__ import annotations

import dataclasses
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from data_agent.config import Secret, load_settings
from data_agent.llm.client import LLMResponse
from data_agent.service.api import create_app
from data_agent.service.core import Service

pytestmark = pytest.mark.integration

TOKENS = {"hq": "tok-hq-" + "a" * 32, "sp": "tok-sp-" + "b" * 32, "rj": "tok-rj-" + "c" * 32}
COUNT_SQL = "```sql\nSELECT count(*) AS order_count FROM olist.orders\n```"
REPLIES = {
    "订单一共有多少": COUNT_SQL,
    "删除所有订单": "```sql\nDELETE FROM olist.orders\n```",
    # three-way cross join so it also times out on the small CI fixture
    "很慢的查询": "```sql\nSELECT count(*) AS n FROM olist.geolocation a, olist.geolocation b, olist.geolocation c\n```",
    "按州统计订单": "```sql\nSELECT customer_state, count(*) AS n FROM olist.orders GROUP BY 1 ORDER BY 2 DESC\n```",
    "睡一会儿": "SLEEP",
}


class ScriptedLLM:
    """Answers by question; conclusion calls get a reply without numbers. Thread-safe."""
    model, provider, thinking, temperature = "scripted", "fake", "n/a", None

    def __init__(self):
        self.calls = 0
        self._lock = threading.Lock()

    def complete(self, messages):
        with self._lock:
            self.calls += 1
        user = messages[-1]["content"]
        if "<<<DATA" in user:          # the conclusion call (summarize_user.txt)
            text = "结果见表格。"
        else:
            text = next((v for k, v in REPLIES.items() if k in user), "CANNOT_ANSWER")
            if text == "SLEEP":
                time.sleep(2)
                text = COUNT_SQL
            if len(messages) > 2:          # a repair turn: give the same SQL back (the repair stops)
                text = next((v for k, v in REPLIES.items() if k in messages[1]["content"]), text)
        return LLMResponse(text=text, request_model=self.model, response_model=self.model, thinking="n/a",
                           provider="fake", prompt_tokens=10, completion_tokens=5, latency_ms=1,
                           finish_reason="stop")


@pytest.fixture(scope="module")
def base_settings():
    s = load_settings()
    if not all(s.passwords.get(a) for a in ("agent_hq", "agent_sp", "agent_rj", "meta_rw")):
        pytest.skip("run scripts/setup_db.ps1 first")
    return dataclasses.replace(s, api_tokens={r: Secret(t) for r, t in TOKENS.items()},
                               service={**s.service, "API_CORS_ORIGINS": "", "API_RATE_PER_MIN": "1000",
                                        "API_TIMEOUT_S": "60"})


@pytest.fixture(scope="module")
def client(base_settings):
    settings = dataclasses.replace(base_settings, statement_timeout_ms=300)
    svc = Service(settings, source="api", llm=ScriptedLLM())
    with TestClient(create_app(svc)) as c:
        yield c
    svc.close()


def auth(role):
    return {"Authorization": f"Bearer {TOKENS[role]}"}


def ask(client, role, q):
    return client.post("/query", json={"question": q}, headers=auth(role))


def test_auth_required(client):
    assert client.post("/query", json={"question": "订单一共有多少"}).status_code == 401
    assert client.post("/query", json={"question": "x"}, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.post("/query", json={"question": "x"},
                       headers={"Authorization": f"Bearer {TOKENS['sp'].upper()}"}).status_code == 401
    assert client.get(f"/runs/{uuid.uuid4()}").status_code == 401


def test_input_limits(client):
    assert ask(client, "sp", "x" * 501).status_code == 422
    assert client.post("/query", json={"question": "q", "role": "hq"}, headers=auth("sp")).status_code == 422
    big = client.post("/query", content=b'{"question": "' + b"x" * 9000 + b'"}', headers={
        **auth("sp"), "Content-Type": "application/json"})
    assert big.status_code == 413
    assert client.get("/runs/not-a-uuid", headers=auth("sp")).status_code == 422


def test_roles_see_their_own_rows(client):
    counts = {}
    for role in ("hq", "sp", "rj"):
        r = ask(client, role, "订单一共有多少？")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "ok" and body["columns"] == ["order_count"]
        assert body["executed_sql"] and any(rw.startswith("G10") for rw in body["rewrites"])
        counts[role] = body["rows"][0][0]
        if role != "hq":
            assert "权限" in body["conclusion"]
    assert counts["hq"] > counts["sp"] > 0 and counts["rj"] > 0 and counts["sp"] != counts["rj"]
    for token in TOKENS.values():
        assert token not in r.text


def test_guard_rejection_is_4xx_with_rule(client):
    r = ask(client, "hq", "删除所有订单")
    assert r.status_code == 422
    body = r.json()
    assert body["status"] == "rejected" and body["guard"]["rule_id"] and body["guard"]["category"] == "security"
    assert body["guard"]["rule_id"] in body["message"] and body["rows"] == []


def test_statement_timeout_is_504(client):
    r = ask(client, "hq", "很慢的查询")
    assert r.status_code == 504 and r.json()["status"] == "timeout"
    assert "canceling" not in r.text and "取消" in r.json()["message"]


def test_request_deadline_is_504(base_settings):
    settings = dataclasses.replace(base_settings, service={**base_settings.service, "API_TIMEOUT_S": "0.5"})
    svc = Service(settings, source="api", llm=ScriptedLLM(), roles=("hq",))
    try:
        with TestClient(create_app(svc)) as c:
            r = c.post("/query", json={"question": "睡一会儿"}, headers=auth("hq"))
        assert r.status_code == 504 and r.json()["error_class"] == "request_deadline"
    finally:
        svc.close()


def test_runs_are_visible_to_their_role_only(client, base_settings):
    run_id = ask(client, "sp", "按州统计订单").json()["run_id"]
    rec = client.get(f"/runs/{run_id}", headers=auth("sp"))
    assert rec.status_code == 200 and rec.json()["role"] == "sp" and rec.json()["source"] == "api"
    for other in ("rj", "hq"):
        assert client.get(f"/runs/{run_id}", headers=auth(other)).status_code == 404
        assert client.get(f"/runs/{run_id}/trace", headers=auth(other)).status_code == 404
    assert client.get(f"/runs/{uuid.uuid4()}", headers=auth("sp")).status_code == 404
    tr = client.get(f"/runs/{run_id}/trace", headers=auth("sp")).json()["steps"]
    types = [s["step"] for s in tr]
    assert types[:3] == ["generate", "guard", "execute"] and "summarize" in types
    gen = tr[0]
    assert "raw" not in gen["output"] and set(gen["input"]) <= {"question", "prompt_version"}
    ex = next(s for s in tr if s["step"] == "execute")
    assert "rows_sample" not in ex["output"]
    # a run of another source (mcp) with the same role is not visible through the API
    mcp = Service(base_settings, source="mcp", llm=None, roles=("sp",))
    try:
        mcp_run = mcp.run_sql("SELECT count(*) FROM olist.orders", "sp").run_id
    finally:
        mcp.close()
    assert client.get(f"/runs/{mcp_run}", headers=auth("sp")).status_code == 404


def test_trace_error_text_stays_internal(client):
    run_id = ask(client, "hq", "很慢的查询").json()["run_id"]
    steps = client.get(f"/runs/{run_id}/trace", headers=auth("hq")).json()["steps"]
    ex = next(s for s in steps if s["step"] == "execute")
    assert ex["error"] == "error" and ex["output"]["error_class"] == "timeout"


def test_health_has_no_details(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "meta": True, "olist": True}


def test_cors_off_by_default(client):
    r = client.options("/query", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}


def test_cors_wildcard_refused(base_settings):
    s = dataclasses.replace(base_settings, service={**base_settings.service, "API_CORS_ORIGINS": "*"})
    with pytest.raises(ValueError):
        create_app(settings=s)


def test_rate_limit(base_settings):
    settings = dataclasses.replace(base_settings, service={**base_settings.service, "API_RATE_PER_MIN": "2"})
    svc = Service(settings, source="api", llm=ScriptedLLM(), roles=("sp",))
    try:
        with TestClient(create_app(svc)) as c:
            codes = [c.get(f"/runs/{uuid.uuid4()}", headers=auth("sp")).status_code for _ in range(3)]
        assert codes == [404, 404, 429]
    finally:
        svc.close()
