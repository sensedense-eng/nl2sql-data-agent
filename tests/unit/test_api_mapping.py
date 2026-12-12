"""Stage 4 U4: HTTP status mapping (Q4-2), fixed error texts, rate limiter, service LLM budget."""
import uuid

import pytest

from data_agent.agent.pipeline import RunResult
from data_agent.db.executor import ExecResult
from data_agent.llm.client import FakeLLM, LLMError
from data_agent.service.api import MESSAGES, QueryIn, RateLimiter, query_response
from data_agent.service.core import BUDGET_MARK, ServiceBudgetExceeded, ServiceLLM
from data_agent.sql.guard import GuardResult


def run(status, **kw):
    return RunResult(run_id=uuid.uuid4(), role="sp", status=status, **kw)


def test_ok_and_empty_are_200_with_rows():
    r = run("ok", execution=ExecResult(True, columns=["n"], rows=[(5,)]), executed_sql="SELECT 1")
    code, body = query_response(r, 10)
    assert code == 200 and body["rows"] == [[5]] and body["row_count"] == 1 and body["cache_hit"] is False
    assert query_response(run("empty", execution=ExecResult(True, columns=["n"], rows=[])), 1)[0] == 200


def test_guard_rejection_is_422_with_rule_id():
    g = GuardResult.reject("G1", "security", "only SELECT is allowed")
    code, body = query_response(run("rejected", guard=g, error_code="G1"), 1)
    assert code == 422 and body["guard"]["rule_id"] == "G1" and "G1" in body["message"]


def test_timeout_is_504():
    ex = ExecResult(False, error_class="timeout", error_message="canceling statement due to statement timeout")
    code, body = query_response(run("timeout", execution=ex), 1)
    assert code == 504 and body["status"] == "timeout" and "statement timeout" not in body["message"]


@pytest.mark.parametrize("cls,code,status", [("permission", 403, "forbidden"), ("read_only", 403, "forbidden"),
                                              ("busy", 503, "busy"), ("connection", 503, "busy"),
                                              ("syntax", 200, "error")])
def test_database_errors_hide_the_database_message(cls, code, status):
    ex = ExecResult(False, error_class=cls, error_message='permission denied for table secret_internal_name')
    c, body = query_response(run("error", execution=ex, message=ex.error_message), 1)
    assert (c, body["status"]) == (code, status)
    assert "secret_internal_name" not in str(body)


def test_llm_errors():
    c, body = query_response(run("llm_error", message=f"{BUDGET_MARK}: $0.05 of $0.05 spent"), 1)
    assert (c, body["status"], body["message"]) == (503, "budget_exhausted", MESSAGES["budget"])
    c, body = query_response(run("llm_error", message="HTTP 500 from upstream api.example: key sk-..."), 1)
    assert c == 502 and "sk-" not in str(body) and "example" not in str(body)


def test_question_limits():
    with pytest.raises(ValueError):
        QueryIn(question="")
    with pytest.raises(ValueError):
        QueryIn(question="x" * 501)
    with pytest.raises(ValueError):
        QueryIn(question="ok", role="hq")       # extra fields refused: the role comes from the token
    assert QueryIn(question="x" * 500).question


def test_rate_limiter():
    rl = RateLimiter(2)
    assert rl.allow("sp") and rl.allow("sp") and not rl.allow("sp") and rl.allow("rj")
    assert all(RateLimiter(0).allow("sp") for _ in range(100))


def test_service_llm_budget_counts_recorded_spend():
    spent = {"v": 0.0}
    llm = ServiceLLM(FakeLLM(["a", "b"]), budget_usd=0.05, spent_before=lambda: spent["v"])
    assert llm.complete([{"role": "user", "content": "q"}]).text == "a"
    spent["v"] = 0.0495
    with pytest.raises(ServiceBudgetExceeded) as e:
        llm.complete([{"role": "user", "content": "q"}])
    assert isinstance(e.value, LLMError) and BUDGET_MARK in str(e.value)


def test_no_model_configured_gives_503_not_500():
    """Docker Compose without DEEPSEEK_API_KEY: questions answer 'model unavailable'; nothing else breaks."""
    import dataclasses

    from fastapi.testclient import TestClient

    from data_agent.config import Secret, load_settings
    from data_agent.service.api import create_app

    class NoModelService:
        llm = None
        pipelines = {"hq": None}

    s = dataclasses.replace(load_settings(), api_tokens={"hq": Secret("t" * 40)},
                            service={"API_RATE_PER_MIN": "100"})
    with TestClient(create_app(NoModelService(), settings=s, queue=object())) as c:
        h = {"Authorization": "Bearer " + "t" * 40}
        for path in ("/query", "/jobs"):
            r = c.post(path, json={"question": "订单数"}, headers=h)
            assert r.status_code == 503 and r.json()["error_class"] == "llm_unavailable"
