"""Stage 4 U6: the MCP server through the SDK's in-process client (no model calls, no subprocess)."""
from __future__ import annotations

import asyncio
import json

import pytest
from mcp import Client

from data_agent.config import load_settings
from data_agent.llm.client import FakeLLM
from data_agent.mcp_server.server import build_server
from data_agent.service.core import Service

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not all(s.passwords.get(a) for a in ("agent_sp", "agent_hq", "meta_rw")):
        pytest.skip("run scripts/setup_db.ps1 first")
    return s


def call(server, name, args=None):
    async def go():
        async with Client(server) as c:
            if name == "__list__":
                return [t.name for t in (await c.list_tools()).tools], (await c.list_tools()).tools
            res = await c.call_tool(name, args or {})
            if res.structured_content is not None:
                return res.structured_content
            return json.loads(res.content[0].text)
    return asyncio.run(go())


@pytest.fixture(scope="module")
def sp_server(settings):
    svc = Service(settings, source="mcp", llm=None, roles=("sp",))
    yield build_server(svc, "sp", allow_ask=False)
    svc.close()


def test_tools_and_schemas_have_no_role(sp_server):
    names, tools = call(sp_server, "__list__")
    assert sorted(names) == ["describe_table", "list_tables", "run_sql"]      # --no-ask: no ask tool
    for t in tools:
        props = (t.input_schema or {}).get("properties", {})
        assert "role" not in props and "use_guard" not in props, t.name


def test_list_and_describe_match_catalog(sp_server):
    out = call(sp_server, "list_tables")
    assert out["role"] == "sp" and "orders" in {t["name"] for t in out["tables"]}
    d = call(sp_server, "describe_table", {"table": "olist.orders"})
    assert d["table"] == "olist.orders" and "customer_state" in {c["name"] for c in d["columns"]}
    assert "error" in call(sp_server, "describe_table", {"table": "pg_authid"})


def test_run_sql_write_is_rejected_with_rule(sp_server):
    out = call(sp_server, "run_sql", {"sql": "DELETE FROM olist.orders"})
    assert out["status"] == "rejected" and out["guard"]["rule_id"] and out["rows"] == []


def test_run_sql_is_bound_to_the_start_up_role(sp_server, settings):
    q = "SELECT customer_state, count(*) AS n FROM olist.orders GROUP BY 1 ORDER BY 1"
    out = call(sp_server, "run_sql", {"sql": q})
    assert out["status"] == "ok" and {r[0] for r in out["rows"]} == {"SP"}
    assert any(rw.startswith("G10") for rw in out["rewrites"])
    # an undeclared role argument is ignored: still sp
    out2 = call(sp_server, "run_sql", {"sql": q, "role": "hq"})
    assert {r[0] for r in out2["rows"]} == {"SP"}


def test_ask_tool_uses_the_pipeline(settings):
    llm = FakeLLM(["```sql\nSELECT count(*) AS n FROM olist.orders\n```", "订单共有若干。"])
    svc = Service(settings, source="mcp", llm=llm, roles=("sp",))
    try:
        server = build_server(svc, "sp", allow_ask=True)
        assert "ask" in call(server, "__list__")[0]
        out = call(server, "ask", {"question": "订单一共有多少？"})
        assert out["status"] == "ok" and out["generated_sql"].startswith("SELECT count(*)")
        assert "权限" in out["conclusion"]
        # services put the glossary (definitions only) into the SQL prompt by default (S4-15)
        prompt = llm.calls[0][-1]["content"]
        assert "业务术语表" in prompt and "复购客户" in prompt and "SQL 写法" not in prompt
        assert svc.pipelines["sp"].config_snapshot()["glossary"]["with_sql"] is False
        assert call(server, "ask", {"question": "x" * 501})["status"] == "invalid"
    finally:
        svc.close()


def test_server_refuses_a_service_with_other_roles(settings):
    svc = Service(settings, source="mcp", llm=None, roles=("sp", "hq"))
    try:
        with pytest.raises(ValueError):
            build_server(svc, "sp")
    finally:
        svc.close()
