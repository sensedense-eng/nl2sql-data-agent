"""Command line entry point.

    python -m data_agent ask "问题" --role sp [--show-sql] [--present] [--json]
    python -m data_agent run-sql "SELECT ..." --role sp [--json]

Exit codes: 0 ok/empty, 1 could not answer (cannot_answer, error, timeout, llm_error),
2 usage or configuration error, 3 rejected by the SQL guard.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from data_agent.config import APP_ROLES, ConfigError, Settings, load_settings
from data_agent.trace.recorder import TraceRecorder, json_safe

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REJECTED = 0, 1, 2, 3


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="data-agent", description="NL2SQL data agent (stage 1)")
    sub = p.add_subparsers(dest="command", required=True)
    for name, arg, help_ in (("ask", "question", "中文问题"), ("run-sql", "sql", "SELECT 语句（不经过 LLM）")):
        sp = sub.add_parser(name)
        sp.add_argument(arg, help=help_)
        sp.add_argument("--role", required=True, choices=list(APP_ROLES))
        sp.add_argument("--json", action="store_true", help="输出完整 JSON 结果")
        if name == "ask":
            sp.add_argument("--show-sql", action="store_true")
            sp.add_argument("--present", action="store_true", help="图表选择和文字结论（结论再调用一次 LLM）")
            sp.add_argument("--llm", default="env", help=argparse.SUPPRESS)  # env (LLM_PROVIDER) | test only: fake:<yaml>
        sp.add_argument("--no-trace", action="store_true", help=argparse.SUPPRESS)
    return p


def _llm(spec: str, settings: Settings):
    if spec.startswith("fake:"):
        from data_agent.llm.client import FakeLLM
        return FakeLLM.from_yaml(spec[len("fake:"):])
    if spec != "env":
        raise ConfigError(f"unknown --llm {spec!r}")
    from data_agent.llm.client import OpenAICompatClient
    return OpenAICompatClient(settings)


def result_to_dict(r: Any) -> dict[str, Any]:
    ex = r.execution
    return json_safe({
        "run_id": str(r.run_id), "role": r.role, "status": r.status, "error_code": r.error_code,
        "message": r.message, "question": r.question, "generated_sql": r.generated_sql,
        "executed_sql": r.executed_sql, "rewrites": r.rewrites,
        "columns": ex.columns if ex else [], "rows": ex.rows if ex else [],
        "row_count": ex.row_count if ex else 0, "truncated": ex.truncated if ex else False,
        "limit_reached": r.limit_reached,
        "llm_provider": r.llm_provider, "llm_model": r.llm_model, "prompt_tokens": r.prompt_tokens, "completion_tokens": r.completion_tokens,
        "trace_error": r.trace_error,
        "presentation": r.presentation.as_dict() if getattr(r, "presentation", None) else None,
    })


def _exit_code(status: str) -> int:
    if status in {"ok", "empty"}:
        return EXIT_OK
    if status == "rejected":
        return EXIT_REJECTED
    return EXIT_FAILED


def _print_human(r: Any, settings: Settings, show_sql: bool) -> None:
    from rich.console import Console
    from rich.table import Table

    out, err = Console(), Console(stderr=True)
    if show_sql and r.generated_sql:
        out.print("[bold]SQL[/bold]", r.executed_sql or r.generated_sql, markup=True, highlight=False)
        for rw in r.rewrites:
            out.print(f"  改写: {rw}", highlight=False)
    if r.status == "rejected":
        err.print(f"[red]拒绝执行[/red] 规则 {r.error_code}: {r.message}", highlight=False)
    elif r.status == "cannot_answer":
        err.print(f"[yellow]无法回答[/yellow]: {r.message}", highlight=False)
    elif r.status not in {"ok", "empty"}:
        err.print(f"[red]失败[/red] ({r.status}/{r.error_code}): {r.message}", highlight=False)
    else:
        ex = r.execution
        table = Table(*ex.columns, show_lines=False)
        for row in ex.rows[: settings.display_rows]:
            table.add_row(*("NULL" if v is None else str(v) for v in row))
        out.print(table)
        shown = min(ex.row_count, settings.display_rows)
        note = "（已达到系统 LIMIT 上限，结果可能被截断）" if (ex.truncated or r.limit_reached) else ""
        out.print(f"共 {ex.row_count} 行，显示 {shown} 行{note}", highlight=False)
    p = getattr(r, "presentation", None)
    if p is not None:
        chart = p.chart.kind + (f"（x={p.chart.x}，y={', '.join(p.chart.y)}）" if p.chart.x else "")
        out.print(f"图表：{chart}", highlight=False)
        src = "LLM，已通过数字校验" if p.source == "llm" else f"模板（{p.fallback_reason}）"
        out.print(f"结论（{src}）：{p.conclusion}", highlight=False)
    if r.trace_error:
        err.print(f"[yellow]警告：trace 写入失败[/yellow]：{r.trace_error}", highlight=False)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = _parser().parse_args(argv)
    try:
        settings = load_settings()
        from data_agent.agent.pipeline import Pipeline, load_catalog
        llm = _llm(args.llm, settings) if args.command == "ask" else None
        catalog = load_catalog(settings, args.role)
        recorder = None if args.no_trace else TraceRecorder(settings)
        presenter = glossary = None
        if args.command == "ask":
            from data_agent.schema.glossary import load_glossary
            glossary = load_glossary(with_sql=False)      # same default as the API and MCP (S4-15)
        if getattr(args, "present", False):
            from data_agent.present.conclude import Presenter
            presenter = Presenter(llm)
        with Pipeline(settings, catalog, llm=llm, recorder=recorder, source="cli", presenter=presenter,
                      glossary=glossary) as p:
            r = p.ask(args.question, args.role) if args.command == "ask" else p.run_sql(args.sql, args.role)
    except ConfigError as e:
        print(f"配置错误: {e}", file=sys.stderr)
        return EXIT_USAGE
    if args.json:
        print(json.dumps(result_to_dict(r), ensure_ascii=False))
    else:
        _print_human(r, settings, getattr(args, "show_sql", False))
    return _exit_code(r.status)
