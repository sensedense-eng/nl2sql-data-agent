"""Cost estimate from a measured BIRD pipeline run (stage 2, F2 / decision S2-16).

    python scripts/bird_cost_estimate.py <eval_run_id>

Reads the per-item usage stored in meta.eval_item.detail.llm (native Gemini usageMetadata: prompt,
candidates, thoughts, cached) and prices from config/llm_prices.yaml. Estimates:
- one smoke run (50 items) = the measured run's own token totals, priced per model;
- one full run (500 items): prompt size mostly depends on the database schema, so each database's mean
  tokens per item in the measured run are multiplied by that database's item count in the full set
  (the naive "x 10" figure is printed too).
Other models are priced with the measured model's token counts: an assumption (another model's
thinking length differs), stated in the output.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import uuid
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird.data import load_items  # noqa: E402
from data_agent.config import load_settings  # noqa: E402
from data_agent.evaluation.security import _meta  # noqa: E402
from data_agent.llm.budget import load_prices, price_for  # noqa: E402

SCENARIOS = [("gemini-4-hydrogen", dt.date(2026, 12, 7)), ("gemini-3.8-flash", dt.date(2026, 12, 7)),
             ("gemini-3.8-flash", dt.date(2027, 1, 1))]
KEYS = ("prompt_tokens", "cached_tokens", "output_tokens", "thoughts_tokens")


def main() -> int:
    rid = uuid.UUID(sys.argv[1])
    with _meta(load_settings()) as c:
        rows = c.execute("SELECT db_id, detail->'llm' FROM meta.eval_item WHERE eval_run_id = %s", (rid,)).fetchall()
        usage, cfg = c.execute("SELECT usage, config FROM meta.eval_run WHERE eval_run_id = %s", (rid,)).fetchone()
    rows = [(db, u) for db, u in rows if u and u.get("prompt_tokens") is not None]
    n = len(rows)
    tot = {k: sum(u.get(k) or 0 for _, u in rows) for k in KEYS}
    per_db: dict[str, dict[str, float]] = defaultdict(lambda: dict.fromkeys(KEYS, 0.0))
    cnt: Counter[str] = Counter()
    for db, u in rows:
        cnt[db] += 1
        for k in KEYS:
            per_db[db][k] += u.get(k) or 0
    items, _ = load_items()
    full_counts = Counter(it.db_id for it in items)
    mean = {k: v / n for k, v in tot.items()}
    missing = sorted(db for db in full_counts if not cnt[db])     # not measured: overall mean per item
    full = {k: sum((per_db[db][k] / cnt[db] if cnt[db] else mean[k]) * full_counts[db] for db in full_counts)
            for k in KEYS}
    prices = load_prices()

    def cost(model: str, on: dt.date, t: dict[str, float]) -> float:
        p = price_for(model, on, prices)
        return p.cost(t["prompt_tokens"], t["output_tokens"] + t["thoughts_tokens"], t["cached_tokens"])

    out = {
        "eval_run_id": str(rid), "measured_model": cfg.get("llm_model"), "thinking": cfg.get("thinking"),
        "items_with_usage": n, "measured_cost_usd": round(usage.get("cost_usd", 0), 4) if usage else None,
        "mean_per_item": {k: round(v / n, 1) for k, v in tot.items()},
        "prices_read_on": prices["read_on"],
        "estimates_usd": [
            {"model": m, "price_date": str(d), "measured_run": round(cost(m, d, tot), 4),
             "smoke_50": round(cost(m, d, tot) * 50 / n, 4),
             "full_500_by_db": round(cost(m, d, full), 3), "full_500_naive_x10": round(cost(m, d, tot) * 500 / n, 3)}
            for m, d in SCENARIOS],
        "assumption": "models other than the measured one are priced with its token counts",
        "databases_not_measured": missing,
    }
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
