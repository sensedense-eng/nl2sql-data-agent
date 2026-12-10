"""Stage 4 U5: the Streamlit page rendered with Streamlit's AppTest against a fake API (no server)."""
from pathlib import Path

import httpx
from streamlit.testing.v1 import AppTest

import data_agent.ui as ui_pkg
from data_agent.ui.client import ApiClient

APP = str(Path(ui_pkg.__file__).parent / "app.py")
OK = {"run_id": "11111111-1111-1111-1111-111111111111", "status": "ok", "message": "",
      "generated_sql": "SELECT count(*) AS n FROM olist.orders",
      "executed_sql": "SELECT COUNT(*) AS n FROM olist.orders LIMIT 1000",
      "rewrites": ["G10: added LIMIT 1000"], "guard": None, "columns": ["month", "n"],
      "rows": [["2017-01", 5], ["2017-02", 7]], "row_count": 2, "truncated": False,
      "chart": {"kind": "line", "x": "month", "y": ["n"], "reason": "time"}, "conclusion": "2 月最多，为 7。",
      "conclusion_source": "llm", "cache_hit": False, "attempts": 1, "latency_ms": 12, "error_class": None}
REJECTED = {**OK, "status": "rejected", "executed_sql": None, "rewrites": [], "columns": [], "rows": [],
            "row_count": 0, "chart": None, "conclusion": None, "conclusion_source": None,
            "guard": {"rule_id": "G4", "category": "security", "message": "function generate_series is not allowed"},
            "message": "查询被安全检查拒绝（规则 G4）"}
TRACE = {"run_id": OK["run_id"], "steps": [{"seq": 1, "attempt": 1, "step": "generate", "input": {}, "output": {},
                                             "error": None, "duration_ms": 5, "tokens": 3}]}


def fake(body, code=200, seen=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((request.method, request.url.path, request.headers.get("authorization")))
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path.endswith("/trace"):
            return httpx.Response(200, json=TRACE)
        return httpx.Response(code, json=body)
    return ApiClient("http://api.test", {"hq": "t-hq", "sp": "t-sp", "rj": "t-rj"},
                     transport=httpx.MockTransport(handler))


def run_app(client, role="sp", question="2017 年每月订单"):
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state["_api"] = client
    at.run()
    at.sidebar.radio[0].set_value(role)
    at.text_input[0].set_value(question)
    at.run()
    next(b for b in at.button if b.label == "提问").click()
    at.run()
    return at


def test_ok_shows_sql_rewrite_chart_table_conclusion():
    seen = []
    at = run_app(fake(OK, seen=seen), role="sp")
    assert not at.exception
    codes = [c.value for c in at.code]
    assert OK["generated_sql"] in codes and OK["executed_sql"] in codes
    assert any("G10" in c.value for c in at.caption)
    assert any("2 月最多" in s.value for s in at.success)
    assert len(at.dataframe) == 1
    assert ("POST", "/query", "Bearer t-sp") in seen       # the role picked chooses the token


def test_rejection_shows_rule_id():
    at = run_app(fake(REJECTED, code=422), role="hq", question="生成从 1 到 10 亿的数字序列")
    assert not at.exception
    assert any("G4" in e.value and "被安全检查拦截" in e.value for e in at.error)
    assert len(at.dataframe) == 0


def test_unreachable_api_is_reported():
    def down(request):
        raise httpx.ConnectError("down")
    client = ApiClient("http://api.test", {"sp": "t"}, transport=httpx.MockTransport(down))
    at = run_app(client)
    assert not at.exception
    assert any("API 不可达" in w.value for w in at.warning)
