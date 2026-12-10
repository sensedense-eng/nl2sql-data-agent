"""Run-to-run noise of repeated BIRD runs, and paired results across configurations (offline, no LLM calls).

    python scripts/bird_noise.py --config A=<id1>,<id2>,<id3> --config AV=<id1>,<id2>,<id3> [--write]

- Per configuration: each run's score; for every pair of its runs, the items that flip (right in one,
  wrong in the other); the items that ever flipped.
- Across the first two configurations: the i-th run of the first against the i-th run of the second
  (paired result and McNemar p), for each i.
- All runs must share model and thinking setting, and every comparison must pass the same-guard check
  (bird.compare.same_guard: same guard blobs, clean working trees).
- --write stores the noise baseline as eval/bird/noise/<model>__<thinking>.json; from then on every paired
  report of a run with that model and thinking setting shows it (bird.compare.write_report).
Item ids and counts only, no BIRD text.
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird.compare import GuardMismatch, noise_baseline, noise_path, paired, same_guard  # noqa: E402
from data_agent.bird.store import MetaStore  # noqa: E402
from data_agent.config import load_settings  # noqa: E402


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", action="append", required=True, help="LABEL=id1,id2,...")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    specs = {}
    for c in args.config:
        label, ids = c.split("=", 1)
        specs[label] = [uuid.UUID(x) for x in ids.split(",") if x]
    with MetaStore(load_settings()) as store:
        all_ids = [rid for ids in specs.values() for rid in ids]
        settings = {(store.config(r) or {}).get("llm_model") for r in all_ids}, \
                   {(store.config(r) or {}).get("thinking") for r in all_ids}
        if len(settings[0]) != 1 or len(settings[1]) != 1:
            raise SystemExit(f"runs differ in model or thinking: {settings}")
        model, thinking = next(iter(settings[0])), next(iter(settings[1]))
        try:
            guard = None
            for rid in all_ids[1:]:
                guard = same_guard(store.git(all_ids[0]), store.git(rid))
        except GuardMismatch as e:
            raise SystemExit(f"refused: {e}") from None
        maps = {rid: store.correct_map(rid) for rid in all_ids}
        labels = {rid: store.label(rid) for rid in all_ids}
    nb = noise_baseline({label: [(str(r), maps[r]) for r in ids] for label, ids in specs.items()})
    nb.update({"model": model, "thinking": thinking, "guard_files": guard})
    cross = []
    names = list(specs)
    if len(names) >= 2:
        a, b = names[0], names[1]
        for i, (ra, rb) in enumerate(zip(specs[a], specs[b]), 1):
            p = paired(maps[ra], maps[rb])
            cross.append({"pair": i, "base": str(ra), "new": str(rb), "base_correct": p["base"]["correct"],
                          "new_correct": p["new"]["correct"], "new_right_base_wrong": p["new_right_base_wrong"],
                          "new_wrong_base_right": p["new_wrong_base_right"], "mcnemar_exact_p": p["mcnemar_exact_p"]})
    nb["cross"] = cross
    if args.write:
        path = noise_path(model, thinking)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(nb, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {path}")
    print(json.dumps({"model": model, "thinking": thinking, "summary": nb["summary"],
                      "flips_per_pair": nb["flips_per_pair"]}, indent=1))
    for label, c in nb["configs"].items():
        print(f"\n{label}: correct {c['correct']} of {c['n']}")
        for pr in c["pairs"]:
            print(f"  {labels[uuid.UUID(pr['runs'][0])]} vs {labels[uuid.UUID(pr['runs'][1])]}: "
                  f"{pr['flips']} flips {pr['items']}")
        print(f"  items ever flipped ({len(c['items_ever_flipped'])}): {c['items_ever_flipped']}")
    for x in cross:
        print(f"\npair {x['pair']}: {x['base_correct']} -> {x['new_correct']}; new-only {x['new_right_base_wrong']}; "
              f"base-only {x['new_wrong_base_right']}; McNemar p = {x['mcnemar_exact_p']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
