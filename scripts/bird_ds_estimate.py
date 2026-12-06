"""DeepSeek cost estimate for BIRD runs from the two measured single-item probes (stage 2, S2-21).

    python scripts/bird_ds_estimate.py <probe_off_eval_run_id> <probe_high_eval_run_id>

Input tokens: every item's prompt is rendered (ours: bird-gen-v1 with the item's catalog; official: the
baseline template + postgresql.json schema, rendering rules of bird_notes section 6) and converted with
the tokens-per-character ratio measured on the probe item (DeepSeek's own count / our rendered length).
Output and thinking tokens: the probe's measured counts, per item (one item only: an upper bound at twice
those counts is printed too). Cache hits are assumed to be zero (conservative). Prices: llm_prices.yaml,
peak and off-peak. Prints JSON; nothing is called.
"""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird import catalog  # noqa: E402
from data_agent.bird.data import load_items, tables_by_db  # noqa: E402
from data_agent.bird.lock import load_lock, verify  # noqa: E402
from data_agent.bird.subset import read_ids  # noqa: E402
from data_agent.config import load_settings  # noqa: E402
from data_agent.evaluation.security import _meta  # noqa: E402
from data_agent.llm.budget import price_for  # noqa: E402
from data_agent.sql.generator import BIRD, build_messages  # noqa: E402

TEMPLATE = "hf_5b256b5a/baseline_inference/prompt_template.txt"
SCHEMAS = "hf_5b256b5a/baseline_inference/schemas/postgresql.json"


def chars(messages: list[dict[str, str]]) -> int:
    return sum(len(m["content"]) for m in messages)


def main() -> int:
    off_id, high_id = map(uuid.UUID, sys.argv[1:3])
    lock = load_lock()
    items, _ = load_items(lock)
    tables = tables_by_db(lock)
    cats = {db: catalog.load(db, tables[db]) for db in tables}
    schema_text = {db: c.render() for db, c in cats.items()}
    template = verify(TEMPLATE, lock=lock).read_text(encoding="utf-8")
    schemas = json.loads(verify(SCHEMAS, lock=lock).read_text(encoding="utf-8"))

    def ours(it) -> int:
        return chars(build_messages(it.question, schema_text[it.db_id], evidence=it.evidence, prompts=BIRD))

    def official(it) -> int:
        block = f"{it.evidence}\n{it.question}" if it.evidence else it.question
        return len(template.format(engine="PostgreSQL", schema=schemas[it.db_id], question_block=block))

    with _meta(load_settings()) as c:
        probes = {}
        for name, rid in (("off", off_id), ("high", high_id)):
            item_id, u = c.execute("SELECT item_id, detail->'llm' FROM meta.eval_item WHERE eval_run_id = %s",
                                   (rid,)).fetchone()
            probes[name] = (int(item_id), u)
    probe_item = next(it for it in items if it.question_id == probes["off"][0])
    ratio = probes["off"][1]["prompt_tokens"] / ours(probe_item)
    overhead_high = probes["high"][1]["prompt_tokens"] - probes["off"][1]["prompt_tokens"]
    price = price_for("deepseek-flash")
    offpeak = price.offpeak
    smoke = set(read_ids())
    sets = {"smoke_50": [it for it in items if it.question_id in smoke], "full_500": items}

    def est(prompt_tokens: float, out: float, p) -> float:
        return (prompt_tokens * p.input + out * p.output) / 1e6

    rows = []
    for setname, its in sets.items():
        tok = {"ours": sum(ours(it) for it in its) * ratio, "official": sum(official(it) for it in its) * ratio}
        for prompt_kind in ("ours", "official"):
            for mode in ("off", "high"):
                u = probes[mode][1]
                n = len(its)
                prompt = tok[prompt_kind] + (overhead_high * n if mode == "high" else 0)
                out = (u["output_tokens"] + (u["thoughts_tokens"] or 0)) * n
                rows.append({"set": setname, "prompt": prompt_kind, "thinking": mode, "items": n,
                             "input_tokens_per_item": round(prompt / n), "output_incl_thinking_per_item": out // n,
                             "offpeak_usd": round(est(prompt, out, offpeak), 3), "peak_usd": round(est(prompt, out, price), 3),
                             "offpeak_usd_if_output_x2": round(est(prompt, 2 * out, offpeak), 3),
                             "peak_usd_if_output_x2": round(est(prompt, 2 * out, price), 3)})
    print(json.dumps({"probe_item": probe_item.question_id, "tokens_per_char": round(ratio, 4),
                      "thinking_prompt_overhead_tokens": overhead_high,
                      "probes": {k: v[1] for k, v in probes.items()}, "estimates": rows}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
