"""Stage 2 numbers, read from meta.eval_run. Nothing is typed by hand (stage2_plan T13).

    python eval/report_stage2.py            # print the markdown
    python eval/report_stage2.py --write    # replace the generated block in docs/stage2_summary.md

Sections: self-check 1 and 2 (latest clean-tree full run of each), the SQL security set with and without
the guard (same selection as report_stage1.py), every clean-tree BIRD pipeline run (runs marked
metric.invalid are listed apart with their reason, never scored), the LLM spend per model, and the paired
comparison reports in eval/bird/reports/.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from report_stage1 import latest, security_section

from data_agent.config import load_settings
from data_agent.evaluation.security import _meta

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "stage2_summary.md"
REPORTS = ROOT / "eval" / "bird" / "reports"
BEGIN, END = "<!-- BEGIN GENERATED: eval/report_stage2.py -->", "<!-- END GENERATED -->"


def _latest_full(conn, kind: str):
    return conn.execute(
        """SELECT eval_run_id, created_at, git_commit, n_total, n_correct, metric FROM meta.eval_run
            WHERE kind = %s AND git_dirty = false AND metric IS NOT NULL AND subset_spec->>'subset' = 'full'
            ORDER BY created_at DESC LIMIT 1""", (kind,)).fetchone()


def _head(row) -> str:
    run_id, created, commit = row[0], row[1], row[2]
    return f"eval_run `{run_id}`，{created:%Y-%m-%d %H:%M}，commit `{commit[:7]}`"


def selfcheck_raw(conn) -> list[str]:
    row = _latest_full(conn, "bird_selfcheck_raw")
    if row is None:
        return ["### 自检 1：gold 原样执行", "", "尚无工作区干净的全量运行。", ""]
    m = row[5]
    ex = m["excluding_gold_failures"]
    out = ["### 自检 1：gold 原样执行（不经过 guard，bird_ro）", "", _head(row) + "。", "",
           f"- ex_official：{m['correct']}/{m['n']}；剔除 gold 失败题后 {ex['correct']}/{ex['n']}"
           f"（{ex['ex_official']:.1%}）",
           f"- gold 失败：{len(m['gold_failures'])} 题" + (
               "：" + "、".join(f"{g['item_id']}（{g['outcome']}）" for g in m["gold_failures"]) if m["gold_failures"] else ""),
           f"- 重跑结果与第一次不同的题：{len(m.get('not_identical', []))}",
           f"- gold 最多返回 {m['gold_rows_max']} 行，最长 {m['gold_ms_max'] / 1000:.2f} 秒；"
           f"gold + pred 合计超过 30 秒的题：{len(m['over_combined_30s'])}", ""]
    return out


def selfcheck_guard(conn) -> list[str]:
    row = _latest_full(conn, "bird_selfcheck_guard")
    if row is None:
        return ["### 自检 2：gold 经过 guard", "", "尚无工作区干净的全量运行。", ""]
    m = row[5]
    rej = m["guard_rejections"]
    out = ["### 自检 2：gold 经过 guard（BIRD 策略，LIMIT 100000）", "", _head(row) + "。", "",
           f"- 放行并答对：{m['correct']}/{m['n']}（{m['ex_official']:.1%}），即当前安全策略下的可达上限",
           f"- 被 guard 拦下：{sum(len(v) for v in rej.values())} 题" + (
               "：" + "；".join(f"{rule} {', '.join(ids)}" for rule, ids in sorted(rej.items())) if rej else ""),
           f"- guard 改写过的题：{m['rewritten']}（{', '.join(f'{k} {v}' for k, v in m['rewrite_kinds'].items())}）；"
           f"改写后结果与原 gold 不同的题：{len(m['not_identical'])}",
           f"- pred 被截断：{len(m['pred_truncated'])}", ""]
    return out


def _mean(usage: dict, key: str) -> str:
    return f"{usage[key] / usage['calls']:,.1f}" if usage and usage.get("calls") else "—"


def pipeline_runs(conn) -> tuple[list[str], dict[str, float]]:
    rows = conn.execute(
        """SELECT eval_run_id, created_at, git_commit, git_dirty, config_name, llm_model, config->>'thinking',
                  subset_spec, n_total, metric, usage
             FROM meta.eval_run WHERE kind = 'bird_ex' ORDER BY created_at""").fetchall()
    spend: dict[str, float] = defaultdict(float)
    table = ["| eval_run | 日期 | commit | 配置 | 模型 | 思考 | 子集 | 题数 | ex_official | ex_set | ex_multiset | "
             "每题输入 / 输出 / 思考 token | 费用 |",
             "|---|---|---|---|---|---|---|---:|---:|---:|---:|---|---:|"]
    invalid, dirty = [], []
    for rid, created, commit, is_dirty, name, model, thinking, spec, n, m, usage in rows:
        cost = float((usage or {}).get("cost_usd") or 0)
        spend[model or "?"] += cost
        if (m or {}).get("invalid"):
            invalid.append(f"- `{str(rid)[:8]}`（{name}，{model}）：{m['invalid']}；费用 ${cost:.4f}")
            continue
        if is_dirty or not m:
            dirty.append(f"- `{str(rid)[:8]}`（{name}）：{'工作区不干净' if is_dirty else '没有指标'}，不计入；费用 ${cost:.4f}")
            continue
        sub = spec.get("subset")
        sub = f"ids:{','.join(map(str, spec['ids']))}" if sub == "ids" else sub
        paused = "（暂停）" if m.get("paused") else ""
        table.append(
            f"| `{str(rid)[:8]}` | {created:%m-%d %H:%M} | `{commit[:7]}` | {name}{paused} | {model} | {thinking} | {sub} | "
            f"{m['n']} | {m['correct']}/{m['n']} = {m['ex_official']:.1%} | {m['ex_set']:.1%} | {m['ex_multiset']:.1%} | "
            f"{_mean(usage, 'prompt_tokens')} / {_mean(usage, 'output_tokens')} / {_mean(usage, 'thoughts_tokens')} | "
            f"${cost:.4f} |")
    out = ["### BIRD 流水线运行（真实 LLM）", "",
           "ex_official 是头条口径（与官方相同，按原始值做集合比较，gold 失败按 0 分）；ex_set、ex_multiset 是辅助口径。"
           "smoke 是开发集（design D20），对外的头条数字来自 holdout。", "", *table, ""]
    if invalid:
        out += ["作废的运行（不计分、不比较）：", "", *invalid, ""]
    if dirty:
        out += ["不计入的运行：", "", *dirty, ""]
    return out, spend


def spend_section(spend: dict[str, float]) -> list[str]:
    total = sum(spend.values())
    return ["### LLM 费用（按 eval_run.usage 中逐次调用的实测用量和 config/llm_prices.yaml 计算）", "",
            *[f"- {model}：${cost:.4f}" for model, cost in sorted(spend.items())],
            f"- **合计：${total:.4f}**", ""]


def paired_section() -> list[str]:
    files = sorted(REPORTS.glob("paired_*.json")) if REPORTS.exists() else []
    if not files:
        return ["### 配对比较", "", "尚无。", ""]
    out = ["### 配对比较（eval/bird/reports/，McNemar 精确检验）", "",
           "| 新 | 基线 | 题数 | 新对基线错 | 新错基线对 | p |", "|---|---|---:|---:|---:|---:|"]
    for f in files:
        r = json.loads(f.read_text(encoding="utf-8"))
        out.append(f"| `{r['new_eval_run_id'][:8]}` | `{r['base_eval_run_id'][:8]}` | {r['n_common']} | "
                   f"{len(r['new_right_base_wrong'])} | {len(r['new_wrong_base_right'])} | {r['mcnemar_exact_p']} |")
    return out + [""]


def render() -> str:
    with _meta(load_settings()) as conn:
        runs, spend = pipeline_runs(conn)
        lines = [BEGIN, "",
                 *selfcheck_raw(conn), *selfcheck_guard(conn),
                 *security_section(latest(conn, "security_sql", "guard"), "SQL 层安全集（guard + 数据库层）"),
                 *security_section(latest(conn, "security_sql", "no_guard"), "纵深防御：关闭 guard，只靠数据库层"),
                 *runs, *spend_section(spend), *paired_section(),
                 END]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    block = render()
    if not args.write:
        print(block)
        return 0
    text = DOC.read_text(encoding="utf-8")
    start, end = text.index(BEGIN), text.index(END) + len(END)
    DOC.write_text(text[:start] + block + text[end:], encoding="utf-8", newline="\n")
    print(f"updated {DOC.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
