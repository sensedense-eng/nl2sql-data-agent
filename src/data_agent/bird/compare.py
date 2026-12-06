"""Paired comparison of two BIRD runs on the same items (stage 2, your decision 2026-12-07).

Configurations are compared item by item, not by total score: with 50 items one item is 2 points and
the confidence interval of a single score is about +-11 points, but the two runs answer the *same*
items, so only the items where they disagree carry information.

- new_only:  items the new run gets right and the base run gets wrong
- base_only: items the new run gets wrong and the base run gets right
- McNemar's exact test on these discordant pairs (two-sided binomial, p = 0.5): with b = len(new_only),
  c = len(base_only), p = min(1, 2 * P(X <= min(b, c))), X ~ Bin(b + c, 0.5). Exact rather than the
  chi-square approximation because b + c is small at smoke size.
- secondary: each run's score with a Wilson 95% interval.
Correctness is ex_official (eval_item.correct). Only items present in both runs are compared; items in
just one run are listed.
"""
from __future__ import annotations

import json
import math
import uuid
from pathlib import Path
from typing import Any

from data_agent.config import PROJECT_ROOT

REPORT_DIR = PROJECT_ROOT / "eval" / "bird" / "reports"


def mcnemar_exact(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def wilson(correct: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = correct / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def _key(i: str) -> tuple[int, str]:
    return (int(i), i) if i.isdigit() else (10 ** 9, i)


def paired(base: dict[str, bool], new: dict[str, bool]) -> dict[str, Any]:
    """base / new: item_id -> correct."""
    common = sorted(set(base) & set(new), key=_key)
    new_only = [i for i in common if new[i] and not base[i]]
    base_only = [i for i in common if base[i] and not new[i]]
    n = len(common)
    cb, cn = sum(base[i] for i in common), sum(new[i] for i in common)
    return {
        "n_common": n,
        "new_right_base_wrong": new_only,
        "new_wrong_base_right": base_only,
        "both_right": sum(1 for i in common if base[i] and new[i]),
        "both_wrong": [i for i in common if not base[i] and not new[i]],
        "mcnemar_exact_p": round(mcnemar_exact(len(new_only), len(base_only)), 4),
        "base": {"correct": cb, "rate": round(cb / n, 4) if n else None,
                 "wilson95": [round(x, 4) for x in wilson(cb, n)]},
        "new": {"correct": cn, "rate": round(cn / n, 4) if n else None,
                "wilson95": [round(x, 4) for x in wilson(cn, n)]},
        "only_in_base": sorted(set(base) - set(new), key=_key),
        "only_in_new": sorted(set(new) - set(base), key=_key),
    }


def render(r: dict[str, Any], base_label: str, new_label: str) -> str:
    b, c = len(r["new_right_base_wrong"]), len(r["new_wrong_base_right"])
    lines = [
        f"# Paired comparison: {new_label} vs {base_label}",
        "",
        f"- items compared: {r['n_common']} (ex_official)",
        f"- **new right, base wrong: {b}** — {', '.join(r['new_right_base_wrong']) or '-'}",
        f"- **new wrong, base right: {c}** — {', '.join(r['new_wrong_base_right']) or '-'}",
        f"- both right: {r['both_right']}; both wrong: {len(r['both_wrong'])} — {', '.join(r['both_wrong']) or '-'}",
        f"- **McNemar exact p = {r['mcnemar_exact_p']}** (two-sided, {b + c} discordant items)",
        "",
        "Secondary (each run alone, Wilson 95% interval):",
        "",
        "| run | correct | rate | 95% CI |",
        "|---|---:|---:|---|",
    ]
    for label, k in ((base_label, "base"), (new_label, "new")):
        x = r[k]
        lo, hi = x["wilson95"]
        lines.append(f"| {label} | {x['correct']}/{r['n_common']} | {x['rate']:.1%} | {lo:.1%} – {hi:.1%} |")
    if r["only_in_base"] or r["only_in_new"]:
        lines += ["", f"Not compared: only in base {r['only_in_base']}, only in new {r['only_in_new']}"]
    return "\n".join(lines) + "\n"


def write_report(store: Any, base_id: uuid.UUID, new_id: uuid.UUID, out_dir: Path = REPORT_DIR) -> tuple[Path, dict[str, Any]]:
    """Paired report for two stored runs -> eval/bird/reports/paired_<new>_vs_<base>.md (+ .json).
    Item ids and counts only, no BIRD text."""
    r = paired(store.correct_map(base_id), store.correct_map(new_id))
    r.update({"base_eval_run_id": str(base_id), "new_eval_run_id": str(new_id)})
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"paired_{str(new_id)[:8]}_vs_{str(base_id)[:8]}"
    md = render(r, store.label(base_id), store.label(new_id))
    (out_dir / f"{stem}.md").write_text(md, encoding="utf-8", newline="\n")
    (out_dir / f"{stem}.json").write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8", newline="\n")
    return out_dir / f"{stem}.md", r
