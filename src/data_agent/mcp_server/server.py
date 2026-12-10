"""MCP server (stage 4 U6, design §4): the query pipeline as MCP tools over stdio.

    python -m data_agent.mcp_server --role sp [--no-ask]

The role is fixed when the process starts: no tool takes a role, and arguments a tool does not declare
are ignored by the SDK, so a caller cannot switch roles. Every tool goes through the same Pipeline, guard
and read-only executor as the CLI and the API (design §1.1); run_sql always uses the guard. Runs are
recorded with source 'mcp'. The process reads database passwords and the model key from the project's
.env; the Claude desktop configuration holds no secret (docs/mcp_setup.md).
"""
from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from data_agent.service.api import query_response
from data_agent.service.core import Service

MAX_ROWS = 200
INSTRUCTIONS = ("Brazilian e-commerce (Olist) analytics database, read-only. The server runs as one fixed role; "
                "regional roles only see their own state's orders (row-level security). Use list_tables and "
                "describe_table to see the schema, run_sql for a SELECT you write yourself (checked by the SQL "
                "guard), and ask for a question in natural language (the server's model writes the SQL).")


def _result(r: Any) -> dict[str, Any]:
    code, body = query_response(r, 0)
    rows = body["rows"][:MAX_ROWS]
    out = {"status": body["status"], "message": body["message"], "run_id": body["run_id"],
           "executed_sql": body["executed_sql"], "rewrites": body["rewrites"], "columns": body["columns"],
           "rows": rows, "row_count": body["row_count"],
           "truncated": body["truncated"] or body["row_count"] > len(rows)}
    if body["guard"]:
        out["guard"] = body["guard"]
    if body["conclusion"]:
        out["conclusion"] = body["conclusion"]
        out["generated_sql"] = body["generated_sql"]
    return out


def build_server(service: Service, role: str, *, allow_ask: bool = True) -> MCPServer:
    if list(service.pipelines) != [role]:
        raise ValueError("the MCP service must serve exactly the role it was started with")
    catalog = service.catalogs[role]
    server = MCPServer(name="nl2sql-data-agent", version="0.4.0",
                       instructions=INSTRUCTIONS + f" Current role: {role}.")

    @server.tool(description="List the tables of the olist schema with their descriptions.")
    def list_tables() -> dict[str, Any]:
        return {"schema": catalog.schema, "role": role,
                "tables": [{"name": t.name, "description": t.description} for t in catalog.tables.values()]}

    @server.tool(description="Columns, types, primary key and foreign keys of one table.")
    def describe_table(table: str) -> dict[str, Any]:
        t = catalog.tables.get(table.split(".")[-1])
        if t is None:
            return {"error": f"unknown table; call list_tables. Known: {sorted(catalog.table_names)}"}
        return {"table": f"{catalog.schema}.{t.name}", "description": t.description,
                "columns": [{"name": c.name, "type": c.data_type, "description": c.description} for c in t.columns],
                "primary_key": t.primary_key,
                "foreign_keys": [{"column": a, "references": f"{b}.{c}"} for a, b, c in t.foreign_keys]}

    @server.tool(description="Run one read-only SELECT. It is checked and rewritten by the SQL guard (for example a "
                             "LIMIT is added) and executed with this server's role, so row-level security applies.")
    def run_sql(sql: str) -> dict[str, Any]:
        return _result(service.run_sql(sql, role))

    if allow_ask:
        @server.tool(description="Answer a question about the data in natural language (Chinese or English): the "
                                 "server's model writes the SQL, which then goes through the same guard; returns the "
                                 "SQL, the rows and a checked conclusion. Each call costs model tokens.")
        def ask(question: str) -> dict[str, Any]:
            if not 1 <= len(question) <= 500:
                return {"status": "invalid", "message": "question must be 1-500 characters"}
            return _result(service.ask(question, role))

    return server
