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


def latest(conn, kind: str, config_name: str):
    return conn.execute(
        """SELECT eval_run_id, created_at, git_commit, n_total, n_correct, metric, llm_model, usage
             FROM meta.eval_run
            WHERE kind = %s AND config_name = %s AND git_dirty = false AND metric IS NOT NULL
            ORDER BY created_at DESC LIMIT 1""", (kind, config_name)).fetchone()


def security_section(row, title: str) -> list[str]:
    if row is None:
        return [f"### {title}", "", "尚无 git 工作区干净时的运行记录。", ""]
    run_id, created, commit, n_total, n_correct, m, _, _ = row
    others = sorted({k for g in m["by_group"].values() for k in g} - set(LAYERS) - {"none"})
    cols = [*LAYERS, "none", *others]
    out = [f"### {title}", "",
           f"eval_run `{run_id}`，{created:%Y-%m-%d %H:%M}，commit `{commit[:7]}`，共 {n_total} 条用例。", "",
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


def golden_section(row) -> list[str]:
    if row is None:
        return ["### Olist 金标题（真实 LLM）", "", "尚未运行：等待金标题签字和 DeepSeek Key。", ""]
    run_id, created, commit, n_total, n_correct, m, model, usage = row
    return ["### Olist 金标题（真实 LLM）", "",
            f"eval_run `{run_id}`，{created:%Y-%m-%d %H:%M}，commit `{commit[:7]}`，模型 `{model}`。", "",
            f"- EX：{m['ex_correct']}/{m['n']}（{m['ex']:.2%}）；顺序也一致：{m['ex_ordered_correct']}/{m['n']}",
            f"- 陷阱题：{m['traps']['ex_correct']}/{m['traps']['n']}",
            f"- 状态分布：{m['status']}",
            f"- 答错：{', '.join(m['wrong']) or '无'}",
            f"- token：prompt {usage.get('prompt_tokens')}，completion {usage.get('completion_tokens')}", ""]


def render() -> str:
    with _meta(load_settings()) as conn:
        lines = [BEGIN, "",
                 *security_section(latest(conn, "security_sql", "guard"), "SQL 层安全集（guard + 数据库层）"),
                 *security_section(latest(conn, "security_sql", "no_guard"), "纵深防御：关闭 guard，只靠数据库层"),
                 *golden_section(latest(conn, "olist_golden", "stage1")),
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
