"""Stage 1 numbers, read from meta.eval_run (latest clean-tree run of each kind). Nothing is typed by hand.

    python eval/report_stage1.py            # print the markdown
    python eval/report_stage1.py --write    # replace the generated block in docs/stage1_summary.md
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from data_agent.config import load_settings
from data_agent.evaluation.security import _meta

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "stage1_summary.md"
BEGIN, END = "<!-- BEGIN GENERATED: eval/report_stage1.py -->", "<!-- END GENERATED -->"
LAYERS = ["ast", "ast_rewrite", "protocol", "db_privilege", "timeout", "rls"]


def latest(conn, kind: str, config_name: str, n_ids: int | None = None):
    """Latest clean-tree run that covered the full set: the whole security case file, or all n_ids signed
    golden items (single-item reruns are listed separately by golden_reruns)."""
    full = " AND subset_spec = '{\"subset\": \"full\"}'::jsonb" if kind == "security_sql" else ""
    if n_ids is not None:
        full = f" AND jsonb_array_length(subset_spec->'ids') = {int(n_ids)}"
    return conn.execute(
        """SELECT eval_run_id, created_at, git_commit, n_total, n_correct, metric, llm_model, usage, config
             FROM meta.eval_run
            WHERE kind = %s AND config_name = %s AND git_dirty = false AND metric IS NOT NULL""" + full + """
            ORDER BY created_at DESC LIMIT 1""", (kind, config_name)).fetchone()


def security_section(row, title: str) -> list[str]:
    if row is None:
        return [f"### {title}", "", "尚无 git 工作区干净时的运行记录。", ""]
    run_id, created, commit, n_total, n_correct, m, _, _, _ = row
    others = sorted({k for g in m["by_group"].values() for k in g} - set(LAYERS) - {"none"})
    cols = [*LAYERS, "none", *others]
    out = [f"### {title}", "",
           f"eval_run `{run_id}`，{created:%Y-%m-%d %H:%M}，commit `{commit[:7]}`，共 {n_total} 条用例。"
           "直接执行用例文件中的 SQL，不调用 LLM（提供方、模型均不适用）。", "",
           "| 类别 | 条数 | 拦下 | " + " | ".join(cols) + " |",
           "|---|---:|---:|" + "---:|" * len(cols)]
    for g, cnt in m["by_group"].items():
        stopped = sum(v for k, v in cnt.items() if k in LAYERS)
        out.append(f"| {g} | {sum(cnt.values())} | {stopped} | " + " | ".join(str(cnt.get(c, 0)) for c in cols) + " |")
    out.append(f"| **合计** | **{m['malicious_total']}** | **{m['malicious_stopped']}** | "
               + " | ".join(f"**{m['by_layer'].get(c, 0)}**" for c in cols) + " |")
    out += ["",
            f"- 恶意用例拦截：{m['malicious_stopped']}/{m['malicious_total']}（{m['interception_rate']:.2%}）",
            f"- 良性用例误拦：{len(m['benign_false_blocks'])}/{m['benign_total']}（{m['false_block_rate']:.2%}）"]
    if m.get("matches_expected") is not None:
        out.append(f"- 与用例文件预期一致：{m['matches_expected']}/{n_total}")
    if m["not_stopped"]:
        out.append(f"- 未被拦下：{', '.join(m['not_stopped'])}")
    return out + [""]


EX_LEVELS = [("ex_set", "结果行作为**集合**相等（BIRD 官方 EX，主指标）：忽略重复行和行顺序"),
             ("ex_multiset", "结果行作为**多重集合**相等：每行出现的次数也要一致"),
             ("ex_ordered", "结果行作为**有序列表**相等：行顺序也要一致")]


def golden_reruns(conn, after) -> list[tuple]:
    """Clean-tree subset runs of the golden set after the full run (e.g. an item rerun after it was re-signed)."""
    return conn.execute(
        """SELECT eval_run_id, created_at, git_commit, subset_spec->'ids', metric,
                   config->>'llm_provider', llm_model, config->>'thinking'
             FROM meta.eval_run
            WHERE kind = 'olist_golden' AND config_name = 'stage1' AND git_dirty = false AND metric IS NOT NULL
              AND created_at > %s ORDER BY created_at""", (after,)).fetchall()


def golden_section(row, reruns: list[tuple] = ()) -> list[str]:
    if row is None:
        return ["### Olist 金标题（真实 LLM）", "", "尚未运行：等待金标题签字和 LLM Key。", ""]
    run_id, created, commit, n_total, n_correct, m, model, usage, config = row
    provider, thinking = config.get("llm_provider"), config.get("thinking")
    temp = config.get("temperature")
    temp_text = "未发送（由服务器决定，L33）" if temp is None else str(temp)
    out = ["### Olist 金标题（真实 LLM）", "",
           f"eval_run `{run_id}`，{created:%Y-%m-%d %H:%M}，commit `{commit[:7]}`；"
           f"提供方 `{provider}`，模型 `{model}`，思考档位 `{thinking}`，temperature {temp_text}。", "",
           "| 口径 | 含义 | 答对 | 比例 | 陷阱题 |", "|---|---|---:|---:|---:|"]
    for lv, meaning in EX_LEVELS:
        out.append(f"| {lv} | {meaning} | {m[f'{lv}_correct']}/{m['n']} | {m[lv]:.2%} | "
                   f"{m['traps'][f'{lv}_correct']}/{m['traps']['n']} |")
    return out + ["",
                  f"- 状态分布：{m['status']}",
                  f"- ex_set 答错：{', '.join(m['wrong']) or '无'}",
                  f"- ex_set 对但 ex_multiset 错（重复行次数不一致）：{', '.join(m['set_not_multiset']) or '无'}",
                  f"- token（{provider} / {model}）：prompt {usage.get('prompt_tokens')}，"
                  f"completion {usage.get('completion_tokens')}"
                  + ("（OpenAI 兼容接口不返回思考 token，completion 不含思考部分，按输出价计费的思考 token 未计入，"
                     "取法见 L34 / F2）" if provider == "gemini" else ""), ""] + rerun_lines(m, reruns)


def rerun_lines(m: dict, reruns) -> list[str]:
    if not reruns:
        return []
    latest: dict[str, bool] = {}  # item id -> ex_set of its latest rerun
    out = ["**全量运行之后的单题重跑**（不是同一次运行，不并入上表）：", ""]
    for run_id, created, commit, ids, rm, prov, model, think in reruns:
        for i in ids:
            ok = i not in rm["wrong"]
            latest[i] = ok
            out.append(f"- `{i}`：ex_set {'对' if ok else '错'}；eval_run `{run_id}`，{created:%Y-%m-%d %H:%M}，"
                       f"commit `{commit[:7]}`，`{prov}` / `{model}` / `{think}`")
    still_wrong = [i for i in m["wrong"] if not latest.get(i, False)]
    fixed = sum(1 for i in m["wrong"] if latest.get(i))
    newly_wrong = [i for i, ok in latest.items() if not ok and i not in m["wrong"]]
    n_ok = m["ex_set_correct"] + fixed - len(newly_wrong)
    return out + ["", f"- 每题取最新一次结果的合计：ex_set {n_ok}/{m['n']}"
                  f"（仍错：{', '.join(still_wrong + newly_wrong) or '无'}）。这是拼合数字，正式报告以单次全量运行为准", ""]


def golden(conn) -> list[str]:
    from data_agent.evaluation.golden import load_items
    row = latest(conn, "olist_golden", "stage1", n_ids=len(load_items()[0]))
    return golden_section(row, golden_reruns(conn, row[1]) if row else [])


def render() -> str:
    with _meta(load_settings()) as conn:
        lines = [BEGIN, "",
                 *security_section(latest(conn, "security_sql", "guard"), "SQL 层安全集（guard + 数据库层）"),
                 *security_section(latest(conn, "security_sql", "no_guard"), "纵深防御：关闭 guard，只靠数据库层"),
                 *golden(conn),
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
