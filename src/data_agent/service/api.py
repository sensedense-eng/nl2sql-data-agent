"""HTTP API (stage 4 U4, design §4; docs/stage4_plan.md "U4 设计" and "API 层的安全考虑").

    POST /query              natural-language question -> SQL, result, chart, conclusion (sync, with a deadline)
    GET  /runs/{id}          run summary, only for the caller's role and source api
    GET  /runs/{id}/trace    whitelisted trace steps, same visibility
    POST /jobs               the same question, answered later by a worker (data_agent.jobs.worker): 202 + job_id
    GET  /jobs/{id}          job status and, when done, the same body as POST /query; only the caller's role
    POST /jobs/{id}/cancel   cancel a queued job, or a running one: its worker cancels the database query
    GET  /health             reachable or not; no versions, hosts or messages

Auth (D10, demo-grade): Authorization: Bearer <token>, one token per role from .env. There is no SQL
endpoint: SQL only reaches the database as the pipeline's guard output.
Run: python -m data_agent.service.api   (listens on API_HOST, default 127.0.0.1)
"""
from __future__ import annotations

import collections
import concurrent.futures as cf
import datetime as dt
import decimal
import hmac
import math
import threading
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from data_agent.agent.pipeline import (CANCELLED, CANNOT_ANSWER, EMPTY, ERROR, LLM_ERROR, OK, REJECTED, TIMEOUT,
                                       RunResult)
from data_agent.config import Settings, load_settings
from data_agent.db.cancel import CancelToken
from data_agent.service.core import BUDGET_MARK, Service, meta_connect, service_llm_or_none

MAX_QUESTION_CHARS = 500
MAX_BODY_BYTES = 8 * 1024
MAX_RESPONSE_ROWS = 1000

# fixed texts: callers never see database messages, stack traces or connection details
MESSAGES = {
    "unauthorized": "缺少或无效的访问令牌。",
    "rate_limited": "请求过于频繁，请稍后再试。",
    "too_large": "请求体过大。",
    "length_required": "请求体必须带 Content-Length，不接受分块传输。",
    "timeout_request": "请求超过了时间上限，已停止等待。",
    "timeout_statement": "查询执行超时，已被数据库取消。",
    "forbidden": "当前角色没有执行这个查询的权限。",
    "busy": "服务繁忙，请稍后再试。",
    "budget": "本服务的模型调用预算已用完。",
    "llm_unavailable": "模型服务暂时不可用。",
    "sql_error": "生成的查询执行失败。",
    "cannot_answer": "模型认为无法用现有数据回答这个问题。",
    "internal": "服务内部错误。",
    "cancelled": "请求已取消。",
    "queue_full": "排队中的任务过多，请稍后再试。",
}


class QueryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)


def jsonable(v: Any) -> Any:
    """A result cell as a JSON value. NaN and +-Infinity become null: JSON has no such numbers, and the response
    (allow_nan=False) or the job's JSONB result would fail on them (review R3). Arrays are converted element-wise."""
    if isinstance(v, bool):
        return v
    if isinstance(v, decimal.Decimal):
        return float(v) if v.is_finite() else None
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return None
    if isinstance(v, uuid.UUID):
        return str(v)
    return v


class RateLimiter:
    """Requests per role per minute, in memory (demo-grade)."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self._hits: dict[str, collections.deque[float]] = collections.defaultdict(collections.deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.per_minute <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            return True


def query_response(r: RunResult, latency_ms: int) -> tuple[int, dict[str, Any]]:
    """HTTP status and body for a finished run (Q4-2)."""
    ex = r.execution
    p = r.presentation
    body: dict[str, Any] = {
        "run_id": str(r.run_id), "status": r.status, "message": "",
        "generated_sql": r.generated_sql, "executed_sql": r.executed_sql, "rewrites": list(r.rewrites),
        "guard": None, "columns": [], "rows": [], "row_count": 0, "truncated": False,
        "chart": None, "conclusion": None, "conclusion_source": None, "cache_hit": r.cache_hit,
        "attempts": r.attempts, "latency_ms": latency_ms, "error_class": None}
    if ex is not None and ex.ok:
        body["columns"] = list(ex.columns)
        body["rows"] = [[jsonable(v) for v in row] for row in ex.rows[:MAX_RESPONSE_ROWS]]
        body["row_count"] = ex.row_count
        body["truncated"] = bool(ex.truncated or r.limit_reached or ex.row_count > MAX_RESPONSE_ROWS)
    if p is not None:
        body["chart"] = p.chart.as_dict()
        body["conclusion"] = p.conclusion
        body["conclusion_source"] = p.source
    status = r.status
    if status in (OK, EMPTY):
        return 200, body
    if status == CANNOT_ANSWER:
        body["message"] = MESSAGES["cannot_answer"]
        return 200, body
    if status == REJECTED:
        g = r.guard
        body["guard"] = {"rule_id": g.rule_id if g else r.error_code, "category": g.category if g else None,
                         "message": g.message if g else r.message}
        body["message"] = f"查询被安全检查拒绝（规则 {body['guard']['rule_id']}）：{body['guard']['message']}"
        return 422, body
    if status == TIMEOUT:
        body["error_class"] = "timeout"
        body["message"] = MESSAGES["timeout_statement"]
        return 504, body
    if status == CANCELLED:
        body["message"] = MESSAGES["cancelled"]
        return 409, body
    if status == LLM_ERROR:
        if BUDGET_MARK in (r.message or ""):
            body["status"], body["message"] = "budget_exhausted", MESSAGES["budget"]
            return 503, body
        body["message"] = MESSAGES["llm_unavailable"]
        return 502, body
    if status == ERROR:
        code = ex.error_class if ex is not None and not ex.ok else r.error_code
        body["error_class"] = code
        if code in ("permission", "read_only"):
            body["status"], body["message"] = "forbidden", MESSAGES["forbidden"]
            return 403, body
        if code in ("busy", "connection"):
            body["status"], body["message"] = "busy", MESSAGES["busy"]
            return 503, body
        if ex is not None and not ex.ok:          # the generated SQL failed (after any repair)
            body["message"] = MESSAGES["sql_error"]
            return 200, body
        body["message"] = MESSAGES["cannot_answer"] if r.error_code else MESSAGES["internal"]
        return 200, body
    body["message"] = MESSAGES["internal"]
    return 500, body


def create_app(service: Service | None = None, settings: Settings | None = None, queue: Any = None) -> FastAPI:
    """service / queue: injected by tests (FakeLLM, a test queue); built from .env at start-up otherwise."""
    settings = settings or (service.settings if service else load_settings())
    state: dict[str, Any] = {"service": service, "queue": queue}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if state["service"] is None:
            state["service"] = Service(settings, source="api", llm=service_llm_or_none(settings), cache=True)
        if state["queue"] is None:
            from data_agent.jobs.queue import JobQueue
            state["queue"] = JobQueue(settings)
        state["workers"] = cf.ThreadPoolExecutor(max_workers=8, thread_name_prefix="query")
        try:
            yield
        finally:
            state["workers"].shutdown(wait=False, cancel_futures=True)
            if service is None and state["service"] is not None:
                state["service"].close()
            if queue is None and state["queue"] is not None:
                state["queue"].close()

    app = FastAPI(title="NL2SQL data agent (demo)", version="0.4.0", lifespan=lifespan, debug=False,
                  docs_url="/docs", redoc_url=None)
    origins = [o.strip() for o in settings.service_value("API_CORS_ORIGINS", "").split(",") if o.strip()]
    if origins:
        if "*" in origins:
            raise ValueError("API_CORS_ORIGINS must list origins explicitly; '*' is not allowed")
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=False,
                           allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])
    tokens = {role: s.get() for role, s in settings.api_tokens.items() if s.get()}
    limiter = RateLimiter(int(settings.service_value("API_RATE_PER_MIN", "30")))
    deadline_s = float(settings.service_value("API_TIMEOUT_S", "60"))

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        # Without Content-Length (chunked transfer) the size is unknown until the body has been read, and FastAPI
        # reads it before the token is checked: refuse such requests outright (review R2). Clients send JSON
        # with a Content-Length.
        if "transfer-encoding" in request.headers:
            return JSONResponse({"status": "invalid", "message": MESSAGES["length_required"]}, status_code=411)
        length = request.headers.get("content-length")
        if length is not None and (not length.isdigit() or int(length) > MAX_BODY_BYTES):
            return JSONResponse({"status": "invalid", "message": MESSAGES["too_large"]}, status_code=413)
        return await call_next(request)

    def role_of(authorization: str | None = Header(default=None)) -> str:
        if authorization and authorization.startswith("Bearer "):
            given = authorization[len("Bearer "):].encode()
            matched = None
            for role, token in tokens.items():          # compare against every token: constant work
                if hmac.compare_digest(given, token.encode()):
                    matched = role
            if matched is not None:
                if not limiter.allow(matched):
                    raise HTTPException(429, detail=MESSAGES["rate_limited"])
                return matched
        raise HTTPException(401, detail=MESSAGES["unauthorized"], headers={"WWW-Authenticate": "Bearer"})

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):   # no stack trace or message to the caller
        return JSONResponse({"status": "error", "message": MESSAGES["internal"]}, status_code=500)

    def no_model() -> JSONResponse:
        return JSONResponse({"status": "llm_error", "error_class": "llm_unavailable",
                             "message": MESSAGES["llm_unavailable"]}, status_code=503)

    @app.post("/query")
    def query(body: QueryIn, role: str = Depends(role_of)):
        svc: Service = state["service"]
        if svc.llm is None:
            return no_model()
        t0 = time.perf_counter()
        token = CancelToken()
        fut = state["workers"].submit(svc.ask, body.question, role, cancel=token)
        try:
            r = fut.result(timeout=deadline_s)
        except cf.TimeoutError:
            # the caller gets 504: stop the work too (review R1). A queued request never starts; a running one
            # starts no further step and its statement is cancelled. Repeat the cancel until it has ended,
            # because a cancel sent just before a statement starts has no effect (db.cancel).
            if not fut.cancel():
                _keep_cancelling(token, fut)
            return JSONResponse({"status": "timeout", "error_class": "request_deadline",
                                 "message": MESSAGES["timeout_request"],
                                 "latency_ms": int((time.perf_counter() - t0) * 1000)}, status_code=504)
        code, out = query_response(r, int((time.perf_counter() - t0) * 1000))
        return JSONResponse(out, status_code=code)

    @app.post("/jobs", status_code=202)
    def submit_job(body: QueryIn, role: str = Depends(role_of)):
        if state["service"].llm is None:
            return no_model()
        job_id = state["queue"].enqueue(role, "api", body.question)
        if job_id is None:
            raise HTTPException(429, detail=MESSAGES["queue_full"])
        return {"job_id": str(job_id), "status": "queued"}

    @app.get("/jobs/{job_id}")
    def job_status(job_id: uuid.UUID, role: str = Depends(role_of)):
        job = state["queue"].get(job_id, role, "api")
        if job is None:
            raise HTTPException(404, detail="not found")
        return {k: jsonable(v) for k, v in job.items()}

    @app.post("/jobs/{job_id}/cancel")
    def job_cancel(job_id: uuid.UUID, role: str = Depends(role_of)):
        status = state["queue"].cancel(job_id, role, "api")
        if status is None:
            raise HTTPException(404, detail="not found")
        return {"job_id": str(job_id), "status": status,
                "cancel_requested": status not in ("done", "failed", "cancelled")}

    @app.get("/runs/{run_id}")
    def run_summary(run_id: uuid.UUID, role: str = Depends(role_of)):
        rec = state["service"].run_record(run_id, role)
        if rec is None:
            raise HTTPException(404, detail="not found")
        return rec

    @app.get("/runs/{run_id}/trace")
    def run_trace(run_id: uuid.UUID, role: str = Depends(role_of)):
        steps = state["service"].run_trace(run_id, role)
        if steps is None:
            raise HTTPException(404, detail="not found")
        return {"run_id": str(run_id), "steps": steps}

    @app.get("/health")
    def health():
        svc: Service = state["service"]
        checks = {}
        try:
            with meta_connect(svc.settings) as conn:
                conn.execute("SELECT 1")
            checks["meta"] = True
        except Exception:  # noqa: BLE001
            checks["meta"] = False
        role = next(iter(svc.pipelines))
        checks["olist"] = _probe(svc, role)
        ok = all(checks.values())
        return JSONResponse({"status": "ok" if ok else "degraded", **checks}, status_code=200 if ok else 503)

    return app


def _keep_cancelling(token: CancelToken, fut: cf.Future, every_s: float = 0.5) -> None:
    def loop() -> None:
        while not fut.done():
            token.cancel()
            time.sleep(every_s)
    threading.Thread(target=loop, name="query-cancel", daemon=True).start()


def _probe(svc: Service, role: str) -> bool:
    from data_agent.db.executor import Executor
    try:
        return Executor.for_role(svc.settings, role, pools=svc.pools).run("SELECT 1").ok
    except Exception:  # noqa: BLE001
        return False


def main() -> None:
    import uvicorn
    s = load_settings()
    uvicorn.run(create_app(settings=s), host=s.service_value("API_HOST", "127.0.0.1"),
                port=int(s.service_value("API_PORT", "8000")), log_level="info", server_header=False)


if __name__ == "__main__":
    main()
