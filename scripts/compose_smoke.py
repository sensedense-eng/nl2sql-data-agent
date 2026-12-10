"""Smoke test of the Docker Compose stack, run inside the api container (no LLM calls):

    docker compose exec -T api python scripts/compose_smoke.py

Checks /health, token auth and job visibility over HTTP, then runs SQL through the same pipeline and guard as
the services: sp sees only SP, hq sees every state, a DELETE is rejected with a rule id. Exit code 0 = pass.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
import uuid

from data_agent.config import load_settings
from data_agent.service.core import Service

API = "http://127.0.0.1:8000"
STATES = "SELECT customer_state, count(*) AS n FROM olist.orders GROUP BY 1 ORDER BY 1"


def http(method: str, path: str, token: str | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(API + path, method=method,
                                 headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
    except (urllib.error.URLError, OSError) as e:      # not reachable: a failed check, not a crash
        return 0, {"error": type(e).__name__}


def main() -> int:
    failures: list[str] = []

    def check(ok: bool, what: str) -> None:
        print(("PASS " if ok else "FAIL ") + what)
        if not ok:
            failures.append(what)

    s = load_settings()
    code, body = http("GET", "/health")
    check(code == 200 and body.get("status") == "ok", f"/health 200 ok ({code} {body})")
    check(http("GET", f"/jobs/{uuid.uuid4()}")[0] == 401, "no token -> 401")
    check(http("GET", f"/jobs/{uuid.uuid4()}", s.api_tokens["hq"].get())[0] == 404, "unknown job -> 404")

    svc = Service(s, source="cli", llm=None, present=False, roles=("hq", "sp"))
    try:
        sp, hq = svc.run_sql(STATES, "sp"), svc.run_sql(STATES, "hq")
        sp_states = {r[0] for r in sp.execution.rows} if sp.execution else set()
        hq_states = {r[0] for r in hq.execution.rows} if hq.execution else set()
        check(sp.status == "ok" and sp_states == {"SP"}, f"sp sees only SP ({sp.status}, {sorted(sp_states)})")
        check(hq.status == "ok" and len(hq_states) > 1, f"hq sees several states ({hq.status}, {len(hq_states)})")
        bad = svc.run_sql("DELETE FROM olist.orders", "sp")
        check(bad.status == "rejected" and bool(bad.guard and bad.guard.rule_id),
              f"DELETE rejected by the guard ({bad.status}, {bad.guard.rule_id if bad.guard else None})")
    finally:
        svc.close()
    print("compose smoke:", "OK" if not failures else f"{len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
