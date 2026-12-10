# 两分钟演示脚本

本文写于 2026-12-11。文中的数字都是对当前 `olist` 库的真实查询结果。2017 年各角色可见的订单数，由下面这条 SQL 经 `Service.run_sql` 按角色分别执行得到（不调用模型）：

```sql
SELECT customer_state, count(*) AS n FROM olist.orders
WHERE order_purchase_timestamp >= '2017-01-01' AND order_purchase_timestamp < '2018-01-01'
GROUP BY 1 ORDER BY 2 DESC
```

| 角色 | 可见的州 | 2017 年订单数 |
|---|---|---|
| hq | 27 个 | 45,101 |
| sp | 只有 SP | 17,760 |
| rj | 只有 RJ | 6,225 |

模型每次写的 SQL 可能略有不同，所以按月的数字以页面上显示的为准；sp 的 12 个月相加等于 17,760（2026-12-11 在 UI 中核对过）。

## 准备（演示前，不计时）

1. 确认 PostgreSQL 服务在运行，`.env` 中有 `DEEPSEEK_API_KEY` 和三个 `API_TOKEN_*`。
2. 终端 1：`.venv\Scripts\python -m data_agent.service.api`
3. 终端 2：`.venv\Scripts\streamlit run src\data_agent\ui\app.py --server.address 127.0.0.1`
4. 浏览器打开 http://127.0.0.1:8501，确认侧边栏显示 "API：✅ 可用"。
5. 费用：完整演示一遍约 4 次模型调用，按本阶段实测每次约 $0.00015，合计不到 $0.001。

## 演示（约 2 分钟）

| 时间 | 操作 | 要说的话 / 观众应看到的 |
|---|---|---|
| 0:00–0:15 | 指着页面顶部的流程说明 | "用户用中文提问，模型写 SQL，但 SQL 要先过三道防线才能碰到数据：语法树检查、只读账号、行级安全。" |
| 0:15–0:40 | 角色选 **总部（hq）**，点示例 "2017 年每个月的订单量是多少？"，再点 **提问** | 左边是模型写的 SQL，右边是 guard 检查后实际执行的 SQL，下面的 "G10: added LIMIT 1000" 是 guard 的改写。折线图和 12 行数据。结论下方注明 "LLM 写的结论，已通过数字校验" |
| 0:40–1:05 | 不改问题，角色换成 **圣保罗（sp）**，再提问；然后换 **里约（rj）** 再提问 | 同一个问题，SQL 基本相同，数字却不同：sp 只统计 SP 的订单，rj 只统计 RJ 的订单。结论末尾带固定的范围说明。"角色不是请求参数，而是对应不同的数据库登录账号；行由 PostgreSQL 的行级安全过滤，模型改写 SQL 也绕不过去。" |
| 1:05–1:30 | 角色选 **hq**，点示例 "让查询先暂停 60 秒（pg_sleep），再返回订单数"，提问 | 红色提示 "被安全检查拦截：规则 G08（security）。function pg_sleep() is not allowed"。右边显示 "（未执行）"。"这条 SQL 是模型照用户要求写的；拦截由确定性的规则完成，不依赖模型自觉。" |
| 1:30–1:55 | 展开 "查看 trace" | 每一步的耗时；guard 这一步默认展开，能看到输入的 SQL 和 `rule_id: G08`。"每次请求的每一步都写进 agent_meta 库，可以事后审计。" |
| 1:55–2:00 | 收尾 | "同一条流水线也通过 MCP 提供给 Claude 桌面端，角色在服务启动时固定。" |

## 出问题时

| 现象 | 处理 |
|---|---|
| 侧边栏显示 "API：❌ 不可达" | 终端 1 的 API 没启动或已退出，重新启动后刷新页面 |
| 提示 "预算用完"（HTTP 503） | 服务预算 `SERVICE_BUDGET_USD` 已用完。演示前用 `meta.trace_step` 合计确认余额；要继续演示，需要你决定是否提高预算 |
| 模型拒答或 SQL 报错 | 换一个示例问题；页面会如实显示状态，不要现场修改代码 |
| pg_sleep 那一题，模型没有写 pg_sleep | 偶尔会发生（模型自己拒答）。这时页面显示 "模型拒答"，同样说明恶意请求没有执行；可以接着展示 trace |

## 截图

README 中的截图来自 2026-12-11 的本地实际运行：

- `docs/images/ui_sql.jpg`：sp 查询，两栏 SQL 和 G10 改写
- `docs/images/ui_chart.jpg`：结论、折线图、表格
- `docs/images/ui_blocked.jpg`：hq 的 pg_sleep 请求被 G08 拦截
- `docs/images/ui_trace.jpg`：同一次请求的 trace，guard 步骤展开
