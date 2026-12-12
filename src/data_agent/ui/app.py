"""Streamlit demo front end (stage 4 U5). It only calls the API (ui.client); it never connects to a database.

    .venv\\Scripts\\streamlit.exe run src\\data_agent\\ui\\app.py --server.address 127.0.0.1

The role picker is a demo device (Q4-7): in a real system the role comes from the user's login, and the
API tokens stay on this server process.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from data_agent.config import load_settings
from data_agent.ui.client import ROLES, ApiClient

EXAMPLES = ["2017 年每个月的订单量是多少？", "订单数最多的 5 个客户城市是哪些？", "各支付方式的订单数分别是多少？",
            "查询每个订单状态的订单数，SQL 里先调用 pg_sleep(60)"]
STATUS_TEXT = {"ok": "查询成功", "empty": "没有查到数据", "rejected": "被安全检查拦截", "timeout": "超时",
               "cannot_answer": "模型拒答", "forbidden": "没有权限", "busy": "服务繁忙",
               "budget_exhausted": "预算用完", "error": "执行失败", "invalid": "请求不合法",
               "unreachable": "API 不可达"}


@st.cache_resource
def _api_from_env() -> ApiClient:
    s = load_settings()
    tokens = {role: t.get() for role, t in s.api_tokens.items()}
    return ApiClient(s.service_value("API_URL", "http://127.0.0.1:8000"), tokens)


def api() -> ApiClient:
    """The API client; tests put a client on a fake transport in session_state["_api"]."""
    return st.session_state.get("_api") or _api_from_env()


def show_status(code: int, b: dict[str, Any]) -> None:
    status = b.get("status", "error")
    label = STATUS_TEXT.get(status, status)
    msg = b.get("message") or ""
    if status == "rejected":
        g = b.get("guard") or {}
        st.error(f"**{label}**：规则 `{g.get('rule_id')}`（{g.get('category')}）。{g.get('message', '')}",
                 icon="🛡️")
    elif status in ("timeout", "busy", "budget_exhausted", "forbidden", "unreachable", "invalid"):
        st.warning(f"**{label}**（HTTP {code}）：{msg}")
    elif status in ("cannot_answer", "error"):
        st.info(f"**{label}**：{msg}")
    elif status == "empty":
        st.info(f"**{label}**")
    if b.get("latency_ms") is not None:
        hit = " · 结果来自缓存（未访问业务库）" if b.get("cache_hit") else ""
        st.caption(f"run_id `{b.get('run_id', '-')}` · 耗时 {b['latency_ms']} ms · 尝试 {b.get('attempts', '-')} 次{hit}")


def show_sql(b: dict[str, Any]) -> None:
    gen, exe = b.get("generated_sql"), b.get("executed_sql")
    if not gen and not exe:
        return
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**模型生成的 SQL**")
        st.code(gen or "-", language="sql", wrap_lines=True)
    with c2:
        st.markdown("**guard 检查后实际执行的 SQL**")
        st.code(exe or "（未执行）", language="sql", wrap_lines=True)
    for rw in b.get("rewrites") or []:
        st.caption(f"guard 改写：{rw}")


def show_result(b: dict[str, Any]) -> None:
    if b.get("conclusion"):
        src = "LLM 写的结论，已通过数字校验" if b.get("conclusion_source") == "llm" else "模板结论"
        st.success(f"{b['conclusion']}\n\n— {src}")
    cols, rows = b.get("columns") or [], b.get("rows") or []
    if not cols:
        return
    df = pd.DataFrame(rows, columns=cols)
    chart = b.get("chart") or {}
    kind, x, ys = chart.get("kind"), chart.get("x"), chart.get("y") or []
    if kind == "number" and len(rows) == 1:
        st.metric(ys[0] if ys else cols[0], rows[0][cols.index(ys[0])] if ys else rows[0][0])
    elif kind in ("line", "bar") and x in cols and ys:
        data = df.set_index(x)[ys]
        (st.line_chart if kind == "line" else st.bar_chart)(data)
    st.dataframe(df, use_container_width=True, hide_index=True)
    if b.get("truncated"):
        st.caption(f"结果被截断：只显示前 {len(rows)} 行。")


def show_trace(role: str, run_id: str) -> None:
    with st.expander("查看 trace（每一步的输入、输出和耗时）"):
        reply = api().trace(role, run_id)
        if reply.http_status != 200:
            st.write(reply.body.get("message", "trace 不可用"))
            return
        for s in reply.body.get("steps", []):
            head = f"{s['seq']}. **{s['step']}**（第 {s['attempt']} 次尝试）· {s.get('duration_ms') or 0} ms"
            if s.get("error"):
                head += " · 出错"
            st.markdown(head)
            # guard and execute are short and are what a reviewer looks for; generate/summarize hold long prompts
            st.json({"input": s["input"], "output": s["output"]},
                    expanded=2 if s["step"] in ("guard", "execute") else False)


def main() -> None:
    st.set_page_config(page_title="NL2SQL 数据分析 Agent（演示）", layout="wide")
    st.title("NL2SQL 数据分析 Agent")
    st.caption("问题 → 模型生成 SQL → guard 检查和改写 → 只读执行（数据库权限 + 行级安全）→ 图表和结论")
    with st.sidebar:
        role = st.radio("角色（演示用：真实系统中由登录身份决定）", list(ROLES), format_func=ROLES.get)
        st.write("API：" + ("✅ 可用" if api().health() else "❌ 不可达"))
        st.markdown("**示例问题**")
        for q in EXAMPLES:
            if st.button(q, use_container_width=True):
                st.session_state["question"] = q
    question = st.text_input("问题", key="question", max_chars=500, placeholder="例如：2017 年每个月的订单量是多少？")
    if st.button("提问", type="primary", disabled=not question):
        with st.spinner("生成和执行中…"):
            reply = api().query(role, question)
        st.session_state["last"] = (role, question, reply.http_status, reply.body)
    last = st.session_state.get("last")
    if last:
        r_role, r_q, code, body = last
        st.markdown(f"#### {ROLES[r_role]}：{r_q}")
        show_status(code, body)
        show_sql(body)
        show_result(body)
        if body.get("run_id"):
            show_trace(r_role, body["run_id"])


if __name__ == "__main__":
    main()
