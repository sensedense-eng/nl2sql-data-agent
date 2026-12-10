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
- types only (stage 3, your instruction 2026-12-07): items scored wrong only because the value types differ
  (ex_set holds after normalising types, ex_official fails; e.g. float vs Decimal), counted per run, with the
  items the new run adds to and removes from this category.
Correctness is ex_official (eval_item.correct). Only items present in both runs are compared; items in
just one run are listed.

Same guard (stage 3, your instruction 2026-12-07): two runs are compared only if the guard files
(GUARD_FILES: the guard itself and the BIRD guard policy) have the same git blob at both runs' commits.
A run from a dirty working tree cannot be checked and is refused too. The blobs go into the report.

Noise baseline (stage 3, your instruction 2026-12-07): the same configuration run several times on the same
items flips some items between right and wrong. scripts/bird_noise.py stores, per model and thinking
setting, how many items flip between each pair of repeated runs (eval/bird/noise/<model>__<thinking>.json);
every paired report whose new run has a stored baseline shows it next to its own discordant count.
"""
from __future__ import annotations

import json
import math
import subprocess
import uuid
from pathlib import Path
from typing import Any

from data_agent.config import PROJECT_ROOT

REPORT_DIR = PROJECT_ROOT / "eval" / "bird" / "reports"
NOISE_DIR = PROJECT_ROOT / "eval" / "bird" / "noise"
GUARD_FILES = ("src/data_agent/sql/guard.py", "src/data_agent/bird/policy.py")


class GuardMismatch(ValueError):
    """The two runs did not run the same guard (or it cannot be verified): not compared."""


def git_blob(commit: str, path: str) -> str | None:
    """Blob id of path at commit, or None when git cannot tell (unknown commit, missing file)."""
    r = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{commit}:{path}"], cwd=PROJECT_ROOT,
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None
    return r.stdout.strip() or None


def same_guard(base: tuple[str | None, bool | None], new: tuple[str | None, bool | None],
               blob=git_blob) -> dict[str, str]:  # type: ignore[no-untyped-def]
    """base / new: (git_commit, git_dirty) of each run. Returns {path: blob}; raises GuardMismatch."""
    for label, (commit, dirty) in (("base", base), ("new", new)):
        if not commit:
            raise GuardMismatch(f"{label} run has no git commit: its guard cannot be verified")
        if dirty is not False:
            raise GuardMismatch(f"{label} run was made from a dirty working tree ({commit[:7]}): "
                                "its guard cannot be verified")
    out = {}
    for path in GUARD_FILES:
        b, n = blob(base[0], path), blob(new[0], path)
        if b is None or n is None:
            raise GuardMismatch(f"{path}: not found at {'base' if b is None else 'new'} commit "
                                f"{(base[0] if b is None else new[0])[:7]}")
        if b != n:
            raise GuardMismatch(f"{path} differs: base {base[0][:7]} ({b[:10]}) vs new {new[0][:7]} ({n[:10]}); "
                                "rerun the base with the current guard")
        out[path] = b
    return out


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


def flips(a: dict[str, bool], b: dict[str, bool]) -> list[str]:
    """Items present in both runs whose correctness differs."""
    return sorted((i for i in set(a) & set(b) if a[i] != b[i]), key=_key)


def noise_baseline(configs: dict[str, list[tuple[str, dict[str, bool]]]]) -> dict[str, Any]:
    """configs: label -> [(eval_run_id, item -> correct), ...] for repeated runs of one configuration.
    Per configuration: each run's score, the flips of every pair of runs, the items that ever flipped;
    overall: the flip counts of all same-configuration pairs."""
    out: dict[str, Any] = {"configs": {}}
    all_pairs: list[int] = []
    for label, runs in configs.items():
        pairs = []
        ever: set[str] = set()
        for x in range(len(runs)):
            for y in range(x + 1, len(runs)):
                f = flips(runs[x][1], runs[y][1])
                pairs.append({"runs": [runs[x][0], runs[y][0]], "flips": len(f), "items": f})
                ever |= set(f)
                all_pairs.append(len(f))
        out["configs"][label] = {
            "runs": [rid for rid, _ in runs],
            "correct": [sum(m.values()) for _, m in runs],
            "n": [len(m) for _, m in runs],
            "pairs": pairs,
            "items_ever_flipped": sorted(ever, key=_key),
        }
    out["flips_per_pair"] = all_pairs
    out["summary"] = ({"pairs": len(all_pairs), "min": min(all_pairs), "max": max(all_pairs),
                       "mean": round(sum(all_pairs) / len(all_pairs), 2)} if all_pairs else None)
    return out


def noise_path(model: str | None, thinking: str | None, noise_dir: Path = NOISE_DIR) -> Path:
    return noise_dir / f"{model}__{thinking}.json"


def load_noise(model: str | None, thinking: str | None, noise_dir: Path = NOISE_DIR) -> dict[str, Any] | None:
    p = noise_path(model, thinking, noise_dir)
    return json.loads(p.read_text(encoding="utf-8")) if model and p.is_file() else None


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
    to = r.get("types_only")
    if to:
        lines += ["", f"Same values, different types (ex_set holds, ex_official fails): base {len(to['base'])} — "
                  f"{', '.join(to['base']) or '-'}; new {len(to['new'])} — {', '.join(to['new']) or '-'}. "
                  f"New in this category with the new run: {', '.join(to['added']) or '-'}; "
                  f"no longer in it: {', '.join(to['removed']) or '-'}."]
    nb = r.get("noise_baseline")
    if nb and nb.get("summary"):
        sm = nb["summary"]
        where = "within" if b + c <= sm["max"] else "above"
        lines += ["", f"Noise baseline ({nb['model']}, thinking {nb['thinking']}; the same configuration run "
                  f"repeatedly on the same items, {sm['pairs']} run pairs): items flipping between two runs of "
                  f"one configuration: {', '.join(map(str, nb['flips_per_pair']))} (min {sm['min']}, max "
                  f"{sm['max']}, mean {sm['mean']}). This comparison's {b + c} discordant items are {where} "
                  "that range."]
    return "\n".join(lines) + "\n"


def write_report(store: Any, base_id: uuid.UUID, new_id: uuid.UUID, out_dir: Path = REPORT_DIR) -> tuple[Path, dict[str, Any]]:
    """Paired report for two stored runs -> eval/bird/reports/paired_<new>_vs_<base>.md (+ .json).
    Item ids and counts only, no BIRD text. Refuses (GuardMismatch) unless both ran the same guard."""
    guard_blobs = same_guard(store.git(base_id), store.git(new_id))
    r = paired(store.correct_map(base_id), store.correct_map(new_id))
    r.update({"base_eval_run_id": str(base_id), "new_eval_run_id": str(new_id), "guard_files": guard_blobs})
    if hasattr(store, "types_only"):
        tb, tn = store.types_only(base_id), store.types_only(new_id)
        r["types_only"] = {"base": sorted(tb, key=_key), "new": sorted(tn, key=_key),
                           "added": sorted(tn - tb, key=_key), "removed": sorted(tb - tn, key=_key)}
    cfg = (store.config(new_id) or {}) if hasattr(store, "config") else {}
    # the noise baselines were measured on the BIRD smoke set: not attached to other datasets (Olist golden)
    bird = not hasattr(store, "kind") or store.kind(new_id) == "bird_ex"
    noise = load_noise(cfg.get("llm_model"), cfg.get("thinking")) if bird else None
    if noise:
        r["noise_baseline"] = {"model": cfg.get("llm_model"), "thinking": cfg.get("thinking"),
                               "flips_per_pair": noise["flips_per_pair"], "summary": noise["summary"],
                               "file": noise_path(cfg.get("llm_model"), cfg.get("thinking")).name}
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"paired_{str(new_id)[:8]}_vs_{str(base_id)[:8]}"
    md = render(r, store.label(base_id), store.label(new_id))
    (out_dir / f"{stem}.md").write_text(md, encoding="utf-8", newline="\n")
    (out_dir / f"{stem}.json").write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8", newline="\n")
    return out_dir / f"{stem}.md", r
