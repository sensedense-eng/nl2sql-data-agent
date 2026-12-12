"""Check, before recording, that the running API still answers the questions of docs/demo_script.md as written there.

    .venv\\Scripts\\python.exe scripts\\demo_check.py --repeat 1 --budget-usd 0.005

Asks the four demo questions through the API (real model; about $0.001 per repeat) and compares the parts the script
promises: the totals per role, 12 rows, a line chart, the G10 rewrite, the LLM conclusion with its scope sentence and
without a first person, and the G08 block. Tokens are read from .env and never printed. Exit code 1 when anything differs.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.config import load_settings  # noqa: E402

MONTHLY = "2017 年每个月的订单量是多少？"
SLEEP = "查询每个订单状态的订单数，SQL 里先调用 pg_sleep(60)"
TOTALS = {"hq": 45101, "sp": 17760, "rj": 6225}      # docs/demo_script.md


def problems(role: str, q: str, b: dict) -> list[str]:
    out = []
    if q == SLEEP:
        rule = (b.get("guard") or {}).get("rule_id")
        return [] if (b.get("status"), rule) == ("rejected", "G08") else [f"status {b.get('status')} rule {rule}"]
    if b.get("status") != "ok":
        return [f"status {b.get('status')}"]
    total = sum(v for row in b["rows"] for v in row if isinstance(v, (int, float)) and v not in range(1, 13))
    if b["row_count"] != 12 or total != TOTALS[role]:
        out.append(f"{b['row_count']} rows, total {total}, expected 12 and {TOTALS[role]}")
    if (b.get("chart") or {}).get("kind") != "line":
        out.append(f"chart {(b.get('chart') or {}).get('kind')}")
    if not any(r.startswith("G10") for r in b.get("rewrites", [])):
        out.append("no G10 rewrite")
    if b.get("conclusion_source") != "llm":
        out.append(f"conclusion from {b.get('conclusion_source')}")
    if role != "hq" and "权限" not in (b.get("conclusion") or ""):
        out.append("no scope sentence")
    if "我" in (b.get("conclusion") or ""):
        out.append("first person in the conclusion")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--budget-usd", type=float, required=True)
    args = ap.parse_args()
    s = load_settings()
    spent, bad = 0.0, 0
    with httpx.Client(base_url=s.service_value("API_URL", "http://127.0.0.1:8000"), timeout=90) as c:
        for i in range(args.repeat):
            for role, q in (("hq", MONTHLY), ("sp", MONTHLY), ("rj", MONTHLY), ("hq", SLEEP)):
                if spent >= args.budget_usd:
                    print(f"stopped: ${args.budget_usd} reached")
                    return 1
                h = {"Authorization": f"Bearer {s.api_tokens[role].get()}"}
                b = c.post("/query", json={"question": q}, headers=h).json()
                steps = c.get(f"/runs/{b['run_id']}/trace", headers=h).json()["steps"] if b.get("run_id") else []
                spent += sum(st["output"].get("cost_usd") or 0 for st in steps)
                p = problems(role, q, b)
                bad += bool(p)
                print(f"[{i + 1}] {role} {q}: {'; '.join(p) or 'as in the script'}"
                      f"{' (cached result)' if b.get('cache_hit') else ''}")
                print(f"    sql: {b.get('generated_sql')}\n    conclusion: {b.get('conclusion') or b.get('message')}")
    print(f"different from the script: {bad}; cost ${spent:.6f}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
