"""The Streamlit front end's only way to the data: HTTP calls to the API (stage 4 U5).

This module must not import psycopg, data_agent.db or data_agent.agent (tests/unit/test_ui_isolation.py).
The three demo tokens stay on the Streamlit server; the browser never receives them (Q4-7).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

ROLES = {"hq": "总部（hq，全部地区）", "sp": "圣保罗（sp，只看 SP）", "rj": "里约（rj，只看 RJ）"}


@dataclass
class ApiReply:
    http_status: int
    body: dict[str, Any]


class ApiClient:
    def __init__(self, base_url: str, tokens: dict[str, str], *, timeout_s: float = 90.0,
                 transport: httpx.BaseTransport | None = None):
        self._tokens = tokens
        self._http = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport)

    def _headers(self, role: str) -> dict[str, str]:
        token = self._tokens.get(role)
        if not token:
            raise KeyError(f"no API token for role {role!r} (run scripts/make_api_tokens.py)")
        return {"Authorization": f"Bearer {token}"}

    def _call(self, method: str, path: str, role: str, **kw: Any) -> ApiReply:
        try:
            r = self._http.request(method, path, headers=self._headers(role), **kw)
        except httpx.HTTPError:
            return ApiReply(0, {"status": "unreachable", "message": "无法连接 API，请确认它已启动。"})
        try:
            body = r.json()
        except ValueError:
            body = {}
        if "detail" in body and "status" not in body:      # FastAPI errors (401 / 404 / 422 / 429)
            detail = body["detail"]
            body = {"status": "invalid", "message": detail if isinstance(detail, str) else "请求不合法。"}
        return ApiReply(r.status_code, body)

    def query(self, role: str, question: str) -> ApiReply:
        return self._call("POST", "/query", role, json={"question": question})

    def trace(self, role: str, run_id: str) -> ApiReply:
        return self._call("GET", f"/runs/{run_id}/trace", role)

    def health(self) -> bool:
        try:
            return self._http.get("/health").status_code == 200
        except httpx.HTTPError:
            return False
