"""Smoke of the MCP server over real stdio with the real model: starts `python -m data_agent.mcp_server --role sp` as a
client would, lists the tools and calls ask. The server's own service budget also applies.

    .venv\\Scripts\\python.exe scripts\\mcp_smoke.py --budget-usd 0.005 ["question" ...]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

import psycopg
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from data_agent.config import load_settings

QUESTIONS = ["2017 年的成交额是多少？", "RJ 2017 年的销售额是多少？"]


def recorded(run_id: str) -> tuple[float, dict]:
    s = load_settings()
    with psycopg.connect(host=s.pg_host, port=s.pg_port, dbname="agent_meta", user="meta_rw",
                         password=s.password("meta_rw").get(), connect_timeout=5) as c:
        return c.execute(
            "SELECT coalesce((SELECT sum((output->>'cost_usd')::float8) FROM meta.trace_step WHERE run_id = r.run_id), 0), "
            "config FROM meta.query_run r WHERE run_id = %s", (run_id,)).fetchone()


async def smoke(questions: list[str], budget: float) -> int:
    spent, bad = 0.0, 0
    params = StdioServerParameters(command=sys.executable, args=["-m", "data_agent.mcp_server", "--role", "sp"])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
        await session.initialize()
        print("tools:", ", ".join(t.name for t in (await session.list_tools()).tools))
        for q in questions:
            if spent >= budget:
                print(f"stopped: ${budget} reached")
                return 1
            res = await session.call_tool("ask", {"question": q})
            body = json.loads(res.content[0].text)
            cost, config = recorded(body["run_id"])
            spent += cost
            g = config.get("glossary")
            bad += body["status"] != "ok" or not g
            print(f"\n{q}\n  status {body['status']} run {body['run_id']} cost ${cost:.6f}\n  glossary {g}\n"
                  f"  sql {body.get('generated_sql')}\n  rows {body['rows'][:3]}\n  conclusion {body.get('conclusion')}")
    print(f"\nproblems {bad}; cost ${spent:.6f}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("questions", nargs="*")
    ap.add_argument("--budget-usd", type=float, required=True)
    a = ap.parse_args()
    sys.exit(asyncio.run(smoke(a.questions or QUESTIONS, a.budget_usd)))
