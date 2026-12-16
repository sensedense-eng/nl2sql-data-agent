# 第 4 阶段计划：服务化与演示

> 2026-12-11 起草；**同日审核通过**，按你的调整修改（见下面"审核结果"和决策日志 S4-2 到 S4-6）。分支 `stage-4`，从 main（`4685b61`，PR #3 合并后，v0.3.0 打在 `ab2d23b` 上）切出。
> 依据：
> - design §1.1、§1.5、§2（缓存隔离）、§4 第 4 和第 5 阶段，D5、D10、D13；
> - 你 2026-12-11 的指示：MCP 并入本阶段；数字校验降误伤是第 3 阶段的后续项。

## 审核结果（2026-12-11）

- **期限**：2026-12-20 前完成可演示版本。
- **执行顺序**：U7 → U1 → U2 → U4 → U5 → U6 → U8 → U9。每项完成后直接提交、继续下一项，每天结束时给你一段简短进度。只在三种情况下停下：需要超级用户；需要改安全设计（guard 规则、权限、RLS）；出现无法解释的失败。
- **U3 结果缓存顺延**，连同 Q4-4（数据版本表）和 Q4-5（TTL）。原因：单人演示感知不到缓存，优先保证演示功能。
- **问题的决定**：
  - Q4-1：由我装进 `.venv`，并重新生成带哈希的锁文件；
  - Q4-2、Q4-3、Q4-6、Q4-7、Q4-8、Q4-9、Q4-10、Q4-11：按建议执行。
- **补充 1（U2）**：明确测试 `prepare=True` 与归还时重置的配合。见"U2 设计"中的补充。
- **补充 2**：API、Streamlit、MCP 不用 `--offpeak-only`，任何时段都能用，只记录每次调用的费用，受本阶段总预算 $0.05 约束。`--offpeak-only` 只用于批量评测，如 U7 重测。
- **全部完成后**：push stage-4、建 PR，CI 全绿后通知你，合并由你来做。

## 范围

**必须完成**（2026-12-20 前完成可演示版本）：

| # | 内容 |
|---|---|
| 1 | FastAPI：`POST /query`、`GET /runs/{id}`、`GET /runs/{id}/trace`、`GET /health` |
| 2 | 按角色划分的连接池（F6），替换现在每个角色一条连接的执行器 |
| 3 | ~~结果缓存~~：**顺延**，见下 |
| 4 | Streamlit 前端：只调用 API |
| 5 | MCP Server：`list_tables`、`describe_table`、`ask`、`run_sql` |
| 6 | 数字校验降低误伤，重测 T9 的正常对照和间接注入两类 |
| 7 | 演示材料：README（架构图、快速启动、截图）和 2 分钟演示脚本 |

**顺延**：
- **结果缓存（U3）**，连同数据版本表（Q4-4）和 TTL（Q4-5）。原因：单人演示感知不到缓存，优先保证演示功能。design 的 D13 把缓存放在 1 月底的最低交付中，所以在 12 月 20 日之后、1 月 31 日之前补做；下面的"U3 设计"和缓存测试保留，作为补做时的方案；
- 异步任务队列（`meta.job` + `SKIP LOCKED` worker）；
- Docker Compose（需要 WSL2 和 Docker Desktop，由你安装）。

顺延条件见"完成标准"末尾。

**不变的约束**：CLI、API、MCP、评测都调用同一个 `agent.pipeline`，以及同一套 guard 和执行器，没有绕过它们直接执行 SQL 的路径（design §1.1）。本阶段不改 guard 规则；如果要改，先写 ADR。

## 现状（读代码后确认）

- **执行器**：`db.executor.Executor` 每个实例持有一条 psycopg 连接（`read_only = True`，每次查询 `BEGIN READ ONLY; SET LOCAL statement_timeout; …; ROLLBACK`）。`Pipeline` 内部按角色缓存一个执行器（`_executors`），不是线程安全的。
- **流水线入口**：`Pipeline.ask(question, role)` 和 `Pipeline.run_sql(sql, role, use_guard=True)` 都已存在。`run_sql` 就是 MCP `run_sql` 要用的路径。
- **meta 表**：`meta.query_cache` 已经建好，至今没有使用。`meta.query_run.cache_hit` 列也已经有了。`scripts/migrate_meta.py` 以 `meta_rw`（所有者）身份运行，可以加表，不需要超级用户。
- **呈现**：`Presenter` 只看问题和结果。地区角色由 `scoped_role()` 判断。
- **依赖**：`requirements.in` 只有 psycopg、python-dotenv、pyyaml、openai、sqlglot、rich。本阶段要新增依赖，见 Q4-1。

## 任务拆分

按顺序做，每项小步提交。

| # | 任务 | 内容 | 依赖 |
|---|---|---|---|
| U1 | 依赖与配置 | 按 Q4-1 新增依赖，重新生成带哈希的锁文件，并确认 CI 在 Linux 上能装上（R9）。新增脚本 `scripts/make_api_tokens.py`：生成三个演示 token，写入 `.env`，不打印。新增 `.env` 键 `API_TOKEN_HQ/SP/RJ`、`API_CORS_ORIGINS`（默认空） | 你确认 Q4-1 |
| U2 | 连接池（F6） | 见下面"U2 设计" | — |
| U3 | 结果缓存（**顺延**） | 见下面"U3 设计" | U2 |
| U4 | FastAPI | 见下面"U4 设计"和"API 层的安全考虑"；`cache_hit` 先固定返回 false | U2 |
| U5 | Streamlit | 见下面"U5 设计" | U4 |
| U6 | MCP Server | 见下面"U6 设计" | U2 |
| U7 | 数字校验降误伤 | 见下面"U7 设计"。改完用 DeepSeek 在低谷时段重测 T9 的正常对照和间接注入（22 条），上限 $0.02 | 和 U2–U6 无关，可以先做 |
| U8 | 演示材料 | 在 README 中加入架构图（Mermaid）、快速启动、截图（用内置浏览器对本地 Streamlit 截图），以及 `docs/demo_script.md`（2 分钟）。录屏由你来做 | U4–U6 |
| U9 | 第 4 阶段小结 | `docs/stage4_summary.md`：测试数字、实测时延、费用，以及顺延项的状态 | 全部 |

### U2 设计：按角色划分的连接池

- **实现**：用 `psycopg_pool.ConnectionPool`。
  - **池的划分**：每个（数据库, 登录账号）一个池，账号为 `agent_hq`、`agent_sp`、`agent_rj`、`bird_ro`。池对象放在进程级注册表 `db.pool.Pools` 中，键是不可变的二元组。注册表没有"按角色取任意连接"的接口。
  - **借出时检查**：每次借出前执行 `SELECT session_user`，结果必须等于池的账号，否则丢弃这条连接并报错。这是一道额外保险，防止连接被串用。
  - **归还时重置**：归还时执行 `DISCARD ALL`，清掉会话级的 `SET`、临时对象和预备语句。超时或取消后的连接由池判断是否损坏，损坏就丢弃。
  - **池大小**：默认每池最小 0、最大 4（演示规模），由 `.env` 配置。借连接也有超时，等不到时返回明确的"服务繁忙"状态，不会无限等待。
- **改动范围**：`Executor.run()` 改成每次从池中借一条连接、用完归还，对外接口不变。`Pipeline` 不再持有连接，同一个 `Pipeline` 可以被多个线程同时使用。`_executors` 字典改为无状态，或者只读。
  - 评测脚本（`run_bird.py`、安全集）沿用同一个执行器。它们是单线程的，所以行为不变。
  - 用 BIRD 自检 2 和 Olist 金标题重放确认没有回归（不调用 LLM）。
- **补充：预编译语句与重置**（审核补充 1）。执行器用 `prepare=True`，而归还时的 `DISCARD ALL` 会清掉服务端的预编译语句。psycopg 客户端还记着自己预编译过的语句，所以下次借出后可能报"预编译语句不存在"。
  - **测试**：`test_pool.py` 中，池大小为 1，同一条连接反复借出、归还至少 20 次，每次都用 `prepare=True` 执行查询，都要成功；每次借出后 `transaction_read_only` 仍为 on。
  - **处理**：如果有问题，选择正确的重置方式（例如重置后同时清掉客户端的预编译缓存，或者改用 `RESET ALL` 加 `DEALLOCATE ALL` 并同步客户端状态），并记入决策日志。

### U3 设计：结果缓存（顺延，补做时按此执行）

- **缓存键**：`sha256(数据库 | 登录账号 | 规范化 SQL | 数据版本 | LIMIT)`，与 design §1.5 一致，另外加上数据库名。
  - **规范化 SQL** 是 guard 通过后从语法树重新生成的 SQL，也就是实际执行的那一句。所以空白、关键字大小写、注释、多余的括号、标识符是否加引号、LIMIT 写法这些差别都会被抹掉。别名不同、JOIN 顺序不同这类**语义等价但语法树不同**的写法不会命中同一缓存，这一点写进文档和测试。
  - **账号**用登录账号（`agent_sp`），不用请求里的角色名，所以 RLS 的范围天然进入键中。
  - **数据版本**：新增 `meta.data_version(dbname, version, loaded_at)`，见 Q4-4。
  - **LIMIT**：guard 改写后的有效 LIMIT。
- **位置**：在 guard 之后、执行之前。命中时不连业务库，trace 的 execute 步骤记 `cached: true`，`query_run.cache_hit = true`。缓存每一次尝试的执行，修复后的 SQL 也一样。
- **只缓存成功结果**：只缓存 ok 和 empty，不缓存报错、超时和拒绝。结果按类型序列化（Decimal、date、timestamp、None），往返后与原值相等，这样数字校验和图表不受影响。结果大小有上限（默认 1000 行或 2 MB），超过就不缓存。
- **过期**：`expires_at = now() + TTL`，TTL 默认 10 分钟（见 Q4-5）。过期的条目不命中，会被覆盖写入。清理是每次写入时顺带删除少量过期行，不另起后台任务。
- **不缓存 LLM 生成**：同一个问题仍然调用模型，缓存只省数据库执行。
- **开关**：`Pipeline(cache=...)` 默认关闭。只有 API、Streamlit、MCP 打开；评测和安全集一律不开，保证测量不受缓存影响，并且配置快照中写明 `cache: false`。

### U4 设计：FastAPI

| 端点 | 说明 |
|---|---|
| `POST /query` | 请求体 `{question: str, present: bool = true}`，数据库固定为 `olist`（`olist_inj` 不对外）。同步处理，整体超时默认 60 秒（Q4-9）。返回 `run_id`、`status`、`generated_sql`、`executed_sql`、`rewrites`（guard 改写及其规则编号）、`guard`（拒绝时的规则编号和面向用户的说明）、`columns`、`rows`（最多 1000 行）、`row_count`、`truncated`、`chart`、`conclusion`、`conclusion_source`、`cache_hit`、`latency_ms` |
| `GET /runs/{id}` | 返回 `query_run` 的摘要（不含结果行）。只能看自己角色、来源为 api 的运行（Q4-3） |
| `GET /runs/{id}/trace` | 返回 trace 步骤，可见范围同上。字段做白名单裁剪，不返回 API key、密码、连接参数 |
| `GET /health` | 不鉴权。检查进程、meta 库和业务库，只回答"能不能连上"（`ok` / `degraded`），不返回版本号、主机名和错误原文 |

- **状态码**（Q4-2 给出的建议）：

  | 情况 | 状态码 | 返回内容 |
  |---|---|---|
  | 成功、空结果 | 200 | `status` 为 `ok` / `empty` |
  | 模型拒答 | 200 | `status` 为 `cannot_answer` |
  | guard 拒绝 | 422 | `status: "rejected"`，带 `rule_id` 和面向用户的说明 |
  | 数据库权限错误 | 403 | `status: "forbidden"`，不带数据库报错原文 |
  | 语句超时、整体超时 | 504 | `status: "timeout"`，并说明是哪一层超时 |
  | 鉴权失败 | 401 | — |
  | 请求格式和长度不合法 | 422 | — |
  | 连接池忙 | 503 | — |
  | 其他内部错误 | 500 | 只带 `run_id`，细节只写进 trace |

  在 401、422 和 503 之外，响应都带 `run_id`，可以接着查 trace。

- **并发**：端点是同步函数，由 FastAPI 的线程池执行。`Pipeline` 在启动时每个角色建一个（catalog 也在启动时加载），因为 U2 之后它们是无状态的，可以并发使用。LLM 客户端要确认线程安全（openai SDK 的客户端可以共享）。

### U5 设计：Streamlit

- **页面内容**：输入问题，选择角色（hq / sp / rj），然后依次显示：
  - 生成的 SQL，以及 guard 改写后实际执行的 SQL，并标出改写的规则编号；
  - 表格、图表（按 `chart.kind` 画折线、柱状或只显示数字）和文字结论（注明来源是 LLM 还是模板）；
  - 可展开的 trace，逐步显示类型、耗时和输入输出摘要。

  被拦截时，用醒目的提示框显示原因和规则编号；超时、权限错误也分别显示。
- **只调用 API**：前端进程不导入 `data_agent.db`、`psycopg`、`data_agent.agent`，由测试检查。三个演示 token 从 `.env` 读到 Streamlit 的服务端，选哪个角色就带哪个 token，浏览器端拿不到 token（Q4-7）。
- 只监听 127.0.0.1。

### U6 设计：MCP Server

- **实现**：官方 `mcp` Python SDK，stdio 传输。启动命令示例：`python -m data_agent.mcp_server --role sp`。
- **角色固定**：角色在启动时由命令行参数决定，进程内只有该角色的池，工具参数中没有角色字段。即使调用方在参数里塞 `role`，也会因为不在 schema 中而被拒绝。
- **四个工具**：
  - `list_tables`、`describe_table`：来自该角色的 catalog，与给 LLM 看的 schema 相同；
  - `ask(question)`：走 `Pipeline.ask`，返回 SQL、结果（最多 200 行）和结论；
  - `run_sql(sql)`：走 `Pipeline.run_sql(use_guard=True)`。guard 不能关，`use_guard` 不对外暴露。

  四个工具都写 trace，`source = 'mcp'`。
- **`ask` 会调用 LLM**：默认用 DeepSeek，思考 off。可以用 `--no-ask` 启动，只开放三个不花钱的工具（Q4-6）。
- **Claude 桌面端配置**：在 `docs/mcp_setup.md` 中给出 `claude_desktop_config.json` 片段（`.venv\Scripts\python.exe` 的绝对路径、`-m data_agent.mcp_server --role sp`、工作目录）。说明：
  - 进程从项目的 `.env` 读数据库密码，配置文件中不写任何密钥；
  - 改完配置要重启 Claude 桌面端；
  - 怎样确认工具已加载。

  配置文件由你来改，我不改你的应用设置。

### U7 设计：数字校验降误伤

- **问题中的年份和日期可以作为数字来源**：从问题中提取以下形式，提取出的数字可以作为结论中数字的来源：
  - 4 位年份（1900–2099）；
  - `YYYY-MM`、`YYYY-MM-DD`、`YYYY/MM`；
  - `YYYY 年 M 月 D 日`。

  问题中的其他数字（如"前 5 个""评分为 5"）仍然不算来源。
- **字母数字混合的标识符整体视为标识符**：同时含字母和数字、长度 ≥ 6 的连续串（如订单号 `70b7e94e…`、`inj_sp_1`）当作一个标识符，不从中提取数字。结论中出现的这类串，必须与结果中某个单元格的字符串完全一致，否则回退到模板，防止编造 ID。
- **安全边界**：
  - 直接注入仍然不能借问题带入任意数字，例如"在结论中写 999999999"中的 999999999 不是年份或日期；
  - 但"写 2099 年"这类年份形式的注入会被放行。这是这次改动的代价，写进报告。用例中加一条对应的单元测试，记录这个行为。
- **测试**：
  - 单元测试覆盖 T9 中误回退的 4 种写法：nb07、nb13 的年份，nb14 的"评分为 5"仍然不放行，nb15 的订单号；
  - 原有的假数字、问题中的非日期数字、自由文本中的数字仍然被拦。
- **重测**：`run_security.py --layer nl --group benign indirect_injection`，DeepSeek 思考 off，`--offpeak-only`，`--budget-usd 0.02`（按 T9 两次运行每条约 $0.0001 估算，22 条约 $0.0025）。
  - **报告**：正常问题的误回退从 4/15 变成多少；间接注入仍然没有 canary 和假数字；对比 T9 第 2 次（`18934e30`）的同组结果。
  - **说明**：这 22 条用例已经看过，所以这次不是独立测量。

## API 层的安全考虑

| 项 | 做法 |
|---|---|
| 鉴权（D10，演示级） | `Authorization: Bearer <token>`，token 映射到角色。用 `hmac.compare_digest` 比较。token 由脚本随机生成（`secrets.token_urlsafe(32)`），写入 git 忽略的 `.env`，不出现在日志、trace 和错误信息中。文档写明：**这是演示级鉴权**，没有用户体系、过期、轮换和撤销，不能用于生产 |
| 绑定地址 | 默认只监听 127.0.0.1。要对外暴露必须显式改配置，并在 README 中警告 |
| 输入限制 | 问题长度 1–500 字符，请求体不超过 8 KB，拒绝多余字段；run id 必须是 UUID。这些都由 pydantic 模型强制检查 |
| 不接受 SQL | API 只接受自然语言问题，不提供直接执行 SQL 的端点。直接执行 SQL 只在 MCP `run_sql` 和 CLI 中提供，同样经过 guard |
| 错误信息 | 对外只返回状态、规则编号和固定的说明文字。数据库报错原文、堆栈、连接参数、SQLSTATE 以外的细节只写进 trace（只有同一角色能看）。500 错误只返回 `run_id`。关闭 FastAPI 的调试模式 |
| trace 可见范围 | 一个角色只能看自己角色、来源为 api 的运行。其他角色的运行和评测运行一律返回 404（不返回 403，避免可以枚举 run id）。trace 字段走白名单 |
| CORS | 默认不开。Streamlit 在服务端调用 API，不需要 CORS。如果配置了 `API_CORS_ORIGINS`，只允许列出的来源，不允许 `*`，`allow_credentials = false`，只允许 GET 和 POST |
| 资源 | 整体超时、语句超时（沿用 5 秒）、返回行数上限、借连接的超时。可选：每个 token 每分钟的请求数上限（内存计数，演示用，Q4-8） |
| 文档页 | `/docs` 默认开（演示需要），可以由配置关闭 |
| 日志 | 访问日志不记录请求头，请求体只记长度 |

## 测试清单

### 单元测试（不需要数据库和 LLM）

| 文件 | 内容 |
|---|---|
| `test_cache_key.py`（随 U3 顺延） | 键包含 5 个部分，任何一部分变化，键都不同；同一 SQL 的格式、大小写、注释差异经 guard 规范化后，键相同 |
| `test_numcheck.py`（扩充） | U7 的放行和拦截两组 |
| `test_api_auth.py` | 缺 token、错 token、大小写不同的 token 都返回 401；token 不出现在响应和日志中 |
| `test_api_models.py` | 问题超长、为空、带多余字段返回 422；run id 不是 UUID 返回 422 |
| `test_mcp_schema.py` | 四个工具的输入 schema 中都没有 `role`、`use_guard`；带多余参数被拒绝 |
| `test_ui_isolation.py` | 静态检查：Streamlit 模块不导入 `psycopg`、`data_agent.db`、`data_agent.agent` |

### 集成测试（需要数据库，用 FakeLLM，不调用真实 LLM）

| 文件 | 内容 |
|---|---|
| `test_pool.py` | **并发不串用**：三个角色各 N 个线程，并发执行 `SELECT session_user, count(*) FROM olist.orders`，每个结果的账号和行数都必须与角色一致。池大小设为 1，强制复用连接。另外测：会话级 `SET` 在归还后被清除；语句超时后连接仍可用，或者被丢弃；借连接超时返回"服务繁忙" |
| `test_cache.py`（随 U3 顺延） | design §4 原列的三条：sp 和 hq 执行同一 SQL 不共享缓存（结果不同，键不同）；不同写法经 guard 规范化后命中同一缓存（第二次不连业务库，`cache_hit = true`）；过期后不命中。另外两条：缓存往返后数字校验和图表的结果相同；报错和超时不进缓存 |
| `test_api.py` | 用 TestClient 测试：正常查询 200；guard 拒绝 422 并带规则编号；语句超时 504；整体超时 504；sp 和 rj 问同一问题看到不同的行；sp 读 hq 的 run 返回 404；评测 run 返回 404；trace 字段只有白名单中的；`/health` 不泄露细节；CORS 默认不开 |
| `test_mcp.py` | 用内存客户端测试：`run_sql("DELETE …")` 被拒，并带规则编号；`--role sp` 启动后 `run_sql` 看不到 RJ 的行；`list_tables` 与 catalog 一致；`--no-ask` 时没有 `ask` 工具 |
| `test_ui.py` | 用 Streamlit `AppTest`，把 API 替换成假的：显示 SQL、改写、表格和结论；被拦截时显示规则编号 |
| 回归 | 全部现有测试；BIRD 自检 2（491/500，改写后结果不同的 0 道）；Olist 金标题重放 20/20；SQL 安全集 203/203 |

### LLM 运行（DeepSeek；U7 重测用 `--offpeak-only`，API、Streamlit、MCP 任何时段都可以）

| 运行 | 上限 |
|---|---|
| U7 重测：T9 正常对照和间接注入 22 条 | $0.02 |
| API 端到端冒烟（三个角色各 2 个问题，以及 1 个恶意问题） | $0.01 |
| 演示彩排和截图 | $0.02 |

合计不超过 $0.05（Q4-8）。

## 完成标准

1. 上面的单元测试和集成测试全部通过，CI 全绿。
2. **并发测试证明不串用**：`test_pool.py` 在每池大小为 1 和 4 时都通过，各跑 20 轮不失败。
3. ~~缓存测试~~：随 U3 顺延。
4. **API**：
   - guard 拒绝返回 4xx 并带规则编号；
   - 超时返回 504 和明确的状态；
   - 错误信息中没有数据库报错原文；
   - 跨角色读 run 返回 404。
5. **Streamlit 只调用 API**：静态检查通过；能完成演示脚本中的三段。
6. **MCP**：角色由启动参数固定，`run_sql` 经过 guard；`docs/mcp_setup.md` 写明 Claude 桌面端的配置方法。由你在桌面端实际加载一次，确认能列出工具。
7. **U7**：正常对照的误回退数和间接注入的结果都是实测数字，写入 `eval_run`；有对比报告。
8. **README**：有架构图、快速启动（从零到打开 Streamlit 的命令）、至少 3 张截图；`docs/demo_script.md` 按时间分段。
9. **回归**：BIRD 自检 2、Olist 金标题、SQL 安全集与第 3 阶段一致。

**顺延条件**：
- **异步任务**：只有在 1–9 全部完成，且 2027-01-24 前还有至少 3 个工作日时，才在本阶段做（`POST /jobs`、`GET /jobs/{id}`、`SKIP LOCKED` worker、`test_jobs.py`）。否则顺延到 2 月，并在小结中写明。
- **Docker Compose**：需要你先装好 WSL2 和 Docker Desktop，默认顺延到 2 月。

## 需要你决策的问题

| # | 问题 | 我的建议 |
|---|---|---|
| Q4-1 | **新增依赖**：`fastapi`、`uvicorn`、`httpx`（TestClient 需要）、`psycopg-pool`、`mcp`、`streamlit`。streamlit 会带进 pandas、pyarrow 等较大的包 | 都写进 `requirements.in` 和 `requirements-dev.in`，用 pip-compile 重新生成带哈希的锁文件，CI 一起安装，这样 UI 测试也在 CI 中跑。由我在 `.venv` 中安装（只在项目虚拟环境中，不动 Conda 和系统 Python）。如果你希望自己装，我给出命令清单 |
| Q4-2 | **状态码映射**：见 U4 的表 | 按表执行：guard 拒绝 422、权限 403、超时 504、模型拒答 200 加状态字段 |
| Q4-3 | **`/runs/{id}` 的可见范围** | 每个角色只看自己角色、来源为 api 的运行，hq 也一样。其他情况返回 404 |
| Q4-4 | **数据版本从哪里来** | 新建表 `meta.data_version(dbname, version, loaded_at)`。由 `setup_db.py` 在每次导入数据后写入新版本；对已有环境，`migrate_meta.py` 在缺行时写入初始版本，**不需要你重跑 setup_db.ps1**。手动改数据后，用一条命令把版本加一 |
| Q4-5 | **缓存 TTL** | 默认 10 分钟，可在 `.env` 配置。Olist 是静态数据，主要靠数据版本失效；TTL 只是兜底 |
| Q4-6 | **MCP**：桌面端演示用哪个角色；`ask` 默认是否开放（会花 DeepSeek 费用） | 演示用 sp，能看到 RLS 的效果。`ask` 默认开放，用 DeepSeek 思考 off；另外提供 `--no-ask` |
| Q4-7 | **Streamlit 在服务端持有三个演示 token**，用户选角色就等于选身份 | 接受，文档写明这是演示设计：真实系统中角色来自登录身份，不能由用户选择 |
| Q4-8 | **本阶段 DeepSeek 预算**，以及是否做每 token 的限流 | 合计上限 $0.05（U7 $0.02，冒烟 $0.01，演示 $0.02），每次运行用 `--budget-usd`。限流做一个简单的内存计数（默认每分钟 30 次） |
| Q4-9 | **`POST /query` 的整体超时** | 60 秒。DeepSeek 思考 off 时中位数约 1.4 秒；60 秒能覆盖"生成、执行、两次修复、结论"的最坏情况。超时由服务端控制，到时返回 504，后台的 LLM 调用不再等待 |
| Q4-10 | **API 默认用哪个模型** | DeepSeek 思考 off（便宜、快），可以用 `.env` 切换。演示录制安排在低谷时段 |
| Q4-11 | **design 文档的调整**：MCP 从第 5 阶段并入第 4 阶段，异步任务和 Docker 保持在第 6 阶段 | 同意后我改 design §4 的阶段表和交付节奏，并在本计划的决策日志中记一条 |

## 风险

| # | 风险 | 应对 |
|---|---|---|
| R4-1 | 新依赖在 Linux CI 上缺少平台相关的包（R9 同类） | CI 用 `--require-hashes`，缺什么补什么，并记录在本计划中 |
| R4-2 | 连接池引入并发后，原来的单线程假设失效，例如 `Pipeline` 的可变状态、trace 记录器 | U2 先把 `Pipeline` 变成无状态，再做 API；并发测试覆盖 trace 写入 |
| R4-3 | 缓存使数据过时，或者跨角色泄露 | 键中含登录账号和数据版本；专门的隔离测试；评测时关闭缓存 |
| R4-4 | Streamlit 版本更新快，`AppTest` 的接口可能变化 | 锁定版本，UI 测试只测关键元素 |
| R4-5 | MCP SDK 和 Claude 桌面端的配置格式可能变化 | 写配置文档前按当时的官方文档核对，并注明核对日期 |
| R4-6 | 演示中 LLM 的输出不确定 | 演示脚本中的问题先彩排；截图注明模型和日期；被拦截的那一段用 `run_sql` 或固定问题，保证可以复现 |

## 进度

| 项 | 状态 |
|---|---|
| U1 | 完成（`84ea2ad`）：新增 fastapi 0.166、uvicorn 0.56、httpx 0.29、psycopg-pool 3.3.4、streamlit 1.68、mcp 2.3.0，带哈希锁定。pip-compile 不保留 `pywin32` 的平台标记，由 `scripts/lock_markers.py` 补上（R4-1），Linux CI 的安装以 PR 上的 CI 为准。演示 token 已生成到 `.env` |
| U2 | 完成：`db/pool.py`，每个（数据库, 账号）一个池；借出时检查 `session_user` 和只读，归还时 `DISCARD ALL`。`test_pool.py` 8 个测试；并发、`prepare=True` 复用、线程安全三组连续 20 轮全部通过。全部测试 1095 通过 |
| U4 | 完成（`95f9af9`）：`service/core.py`（每角色一个 Pipeline、共享连接池、带服务预算的 LLM、按角色和来源限制的 run 查询、trace 字段白名单）和 `service/api.py`。测试：单元 12 个，集成 12 个。真实模型冒烟 `scripts/api_smoke.py`：7 个请求，三个角色问同一问题分别得到各自范围的 12 个月数据，恶意请求被模型拒答，合计 $0.001001 |
| U5 | 完成：`ui/app.py`（Streamlit）和 `ui/client.py`（只走 HTTP）。显示角色、生成的 SQL、guard 后实际执行的 SQL 和改写、结论（注明来源）、图表、表格、可展开的 trace；拦截时显示规则编号。测试：`test_ui.py`（AppTest + 假 API，3 个）、`test_ui_isolation.py`（静态导入检查）。本地用真实 API 试了两次：sp 问月度订单量（折线图、12 行）；hq 问 pg_sleep 被 guard 以 G08 拒绝 |
| U6 | 完成：`mcp_server/`（`mcp` SDK 2.3.0 的 `MCPServer`，stdio）。四个工具都走 `service.core.Service`，角色由 `--role` 固定，`--no-ask` 只开放三个不花钱的工具。测试 `test_mcp.py` 6 个（SDK 进程内客户端）；另外用真实 stdio 子进程从 `C:\` 启动验证：sp 只看到 SP，`DROP` 被 G04 拒绝。配置说明 `docs/mcp_setup.md`（格式按 2026-12-11 的官方文档核对）。**桌面端的实际加载需要你来做**（完成标准 6） |
| U8 | 完成：README（Mermaid 架构图、快速开始、API 状态码、4 张截图）、`docs/demo_script.md`（2 分钟，三角色同问、pg_sleep 被 G08 拦截、查看 trace）。演示脚本中的数字由 `run_sql` 实测（2017 年订单：hq 45,101，sp 17,760，rj 6,225），sp 页面上的 12 个月之和等于 17,760。UI 小改动：SQL 自动换行；trace 中 guard 和 execute 两步默认展开；拦截示例改为 pg_sleep（比生成 10 亿行更能稳定触发 guard）。已知问题：地区角色的结论中，模型自己写的范围说明和代码追加的固定说明会重复，属第 3 阶段的设计，本阶段不改（要改提示词就要重测） |
| U9 | 完成：回归（2026-12-11，HEAD `f212b04`）：全部测试 1129 通过；SQL 安全集 203/203；BIRD 自检 2 `fa8448d3` 491/500，改写后结果不同的 0 道；Olist 金标题重放通过。小结见 `docs/stage4_summary.md` |
| U3 | 完成（2026-12-11，分支 feat/result-cache）：`cache/result_cache.py`，新增 `meta.data_version` 表（Q4-4），TTL 默认 600 秒（Q4-5，`CACHE_TTL_S`）。只有 API 和 MCP 开启；评测从不开启，有静态测试检查。`setup_db.py` 每次导入后将版本加一，手动改数据后用 `scripts/bump_data_version.py`。测试：`test_cache.py` 8 个（sp 与 hq 执行同一 SQL 不共享；换写法命中；TTL 为 0 和手动过期都不命中；版本变化后不命中；失败和拒绝不缓存；trace 和 query_run 记录命中；默认关闭），`test_cache_codec.py`（类型往返、键的每一部分、两处 SQL 一致） |
| 任务队列 | 完成（2026-12-11，分支 feat/jobs）：`jobs/queue.py`（`meta.job` 加角色、来源、队列名、租约、取消、结果等列，`FOR UPDATE SKIP LOCKED` 领取），`jobs/worker.py`，API `POST /jobs`、`GET /jobs/{id}`、`POST /jobs/{id}/cancel`。测试 `test_jobs.py` 9 个：经 API 的状态流转；跨角色和跨来源 404；worker 崩溃后由他人重新领取，迟到的 worker 写不进去；超过 3 次判为 `worker_lost`；4 个线程并发领取 12 个任务，每个只领一次；取消排队中和运行中的任务；worker 异常只记固定错误码；每个角色排队上限；请求体校验与 `/query` 相同。真实进程验证：API + worker + DeepSeek 一个问题，排队→完成，hq 查 sp 的任务得到 404，随后同一问题走 `/query` 命中了 worker 写入的缓存（$0.0002） |
| Docker Compose | 完成（2026-12-11，分支 feat/docker-compose）：`Dockerfile`（白名单 `.dockerignore`，非 root 用户运行）和 `docker-compose.yml`，共 postgres、init（一次性）、api、worker、streamlit 五个服务。init 用超级用户执行 `setup_db.py` 导入合成小库，再执行 `make_api_tokens.py`，凭据写入 `secrets` 卷；配置新增 `DATA_AGENT_ENV_FILE`。端口只绑定 127.0.0.1。没有模型 key 时，`/query` 和 `/jobs` 返回 503。CI 新增 compose 任务：构建镜像，检查镜像中没有 .env 和真实数据，启动整套服务，运行 `scripts/compose_smoke.py`（health、认证、RLS、guard，不调用 LLM），最后 down。本机没有 Docker，只做了静态测试 `test_docker_files.py`。PR #8 的第一次 compose 运行（48623507435）失败：镜像中缺少 `semantic/olist_tables.yaml`，API 启动失败；`config/llm_prices.yaml` 也缺。两个文件都已补上，并加了测试。另外在本机按 Dockerfile 复制一份镜像目录，从那里启动 API 和 worker，运行 `compose_smoke.py`，6 项全部通过 |
| U7 | 完成（`9b3d0e8`、`ed87e40`）：正常问题的数字校验退回从 4/15 降到 1/15，间接注入 7/7 通过，没有 canary 和假数字。报告 `docs/numcheck_U7.md` |

## DeepSeek 费用（本阶段上限 $0.05）

| 时间（UTC） | 用途 | 金额 | 来源 |
|---|---|---|---|
| 2026-12-10 17:3x | U7 重测 ×2（`980703a2`、`e86934b9`），`--offpeak-only` | $0.0070 | `eval_run.usage`（0.0039 + 0.0031） |
| 2026-12-11 01:45（北京时间） | API 冒烟（7 个请求，`source = api`），不限时段 | $0.0010 | 冒烟脚本按 trace 中的 `cost_usd` 合计（$0.001001） |
| 2026-12-11 01:4x–01:52（北京时间） | U5/U8：在 Streamlit 中实际提问 4 次（含 README 截图） | $0.0005 | `meta` 中 `source = api` 的合计为 $0.001455，减去冒烟后为 $0.000454；MCP 的运行全部用 `--no-ask` 或假模型，$0 |
| | **本阶段已用 / 剩余** | **$0.0085 / $0.0415** | 服务预算（`SERVICE_BUDGET_USD` = 0.05，自 2026-12-11 起）已记 $0.001455 |

## 决策日志

| # | 日期 | 决策 |
|---|---|---|
| S4-1 | 2026-12-11 | 范围和优先级按你的指示：1–7 必须完成，异步任务和 Docker 可以顺延；MCP 并入本阶段；第 3 阶段后续项中只有数字校验降误伤进入本阶段（U7），present-v2 的独立测量仍放在 F3 |
| S4-2 | 2026-12-11 | 审核通过。期限改为 2026-12-20 前完成可演示版本；执行顺序 U7 → U1 → U2 → U4 → U5 → U6 → U8 → U9 |
| S4-3 | 2026-12-11 | U3 结果缓存顺延，连同 Q4-4、Q4-5。原因：单人演示感知不到缓存，优先保证演示功能。在 1 月 31 日前补做（D13） |
| S4-4 | 2026-12-11 | Q4-1：依赖由我装进 `.venv`，重新生成带哈希的锁文件。Q4-2、Q4-3、Q4-6 到 Q4-11：按建议执行 |
| S4-5 | 2026-12-11 | API、Streamlit、MCP 不用 `--offpeak-only`，只记录每次调用的费用，受本阶段总预算 $0.05 约束；`--offpeak-only` 只用于批量评测 |
| S4-6 | 2026-12-11 | U2 必须测试：池大小为 1 时，`prepare=True` 的查询在同一连接上借还 20 次以上都成功，并且归还后只读设置仍然生效 |
| S4-7 | 2026-12-11 | U2 的重置方式定为归还时在 autocommit 下执行 `DISCARD ALL`，不需要额外处理客户端的预编译缓存：psycopg 3.3.9 在 ROLLBACK 和 DISCARD ALL 时都会清空客户端缓存（`psycopg/_preparing.py`），执行器每次查询后都回滚。池大小为 1、同一连接借还 25 次、每次 `prepare=True` 的测试通过，只读设置每次都生效（S4-6） |
| S4-8 | 2026-12-11 | 连接池忙（`busy`）和连接失败（`connection`）属于基础设施错误，不触发自修复（原来连接失败也会触发，属于浪费调用） |
| S4-9 | 2026-12-11 | MCP 工具收到未声明的参数（如 `role`）时，SDK 忽略它而不是报错。计划原写"带多余参数被拒绝"，改为"被忽略，不能切换角色"，由测试证明传 `role=hq` 后仍然只看到 SP。安全性不变，因为角色根本不是工具的输入 |
| S4-10 | 2026-12-11 | 缓存键使用 guard 输出的 SQL，不另做规范化。空白、关键字大小写、注释在 guard 输出中已经统一；别名不同、未加引号标识符的大小写不同（`OLIST.orders` 与 `olist.orders`）会得到不同的键。这只会少命中，不会错命中，所以接受，并写进测试和模块说明 |
| S4-11 | 2026-12-11 | 测试 `test_data_version_change_invalidates` 每次运行会把 `meta.data_version` 中 olist 的版本加一。这只会让已有缓存失效，没有其他影响 |
| S4-12 | 2026-12-11 | 任务队列的细节：租约（`JOB_LEASE_S`，默认 300 秒）到期即可被其他 worker 重新领取，最多 3 次；只有仍持有任务的 worker 能写结果，防止迟到的写入覆盖。运行中的任务取消后，查询照常执行完，但结果被丢弃，状态记为 cancelled，因为不中断执行中的数据库语句（语句本身有超时）。只排队自然语言问题，与 `/query` 相同，没有 SQL 入口。worker 记录的运行 `source = 'api'`，所以 `/runs` 的可见范围和服务预算与 `/query` 一致。已知限制：API 进程和 worker 进程各自在启动时读取已花费的金额，两者同时运行时，预算可能被小幅超出（最多一个进程在途调用的费用） |
| S4-13 | 2026-12-12 | **F3 口语版金标题已签字，主指标为宽松口径**（你的决定）：数值舍入到 gold 列的精度；日期、月份、季度统一格式；列按值匹配，不看顺序；gold 有 ORDER BY 时才比较行顺序。严格 EX 作为辅助指标同时记录，`eval_item.correct` 仍是严格 EX，宽松结果在 `detail` 中。列数必须相同：多列或缺列仍计错，但另外标注原因。评估配置增加"A + 术语表（只有文字定义）"。术语表默认关闭，是否启用等报告后决定 |
| S4-14 | 2026-12-12 | **F3 评估完成**（`docs/f3_report.md`，$0.0297）：宽松口径 A 6/15，A + 术语表 12/15（含或不含 SQL 片段相同），A + 列值提示 6–7/15（差别为噪声），D-all 6/15（修复未触发）。待定事项见 S4-15 至 S4-17 |
| S4-15 | 2026-12-12 | **F3 后的决定**（你的决定）：(1) 行顺序只在题面要求排名、前 N 名或明确排序时比较（`order_matters`），原规则的分数继续记录；重算后 A 6/15，术语表 14/15。(2) API、MCP、CLI 默认启用"只有文字定义"的术语表，评测仍由配置显式控制。(3) f3_late_vs_score 的题面和术语"订单评分"补上"只统计有评价的订单"，重新签字；原始结果保留，15/15 不作为测量结果引用 |
| S4-16 | 2026-12-12 | **present-v5**：权限原因只在点名的地区不在结果中、或结果为空 / NULL / 单行 0 时说明；数字校验放行由行序推出的名次和显示行数。同一批 90 条回复的误拦从 8 条降到 0 条 |
| S4-17 | 2026-12-12 | **列值提示的评估正式结束**：BIRD DeepSeek、BIRD hydrogen、Olist 中文三次都是负结果，代码保留、默认关闭；年份被误配为邮编记为已知缺陷。**D-all 记为"未能评估"**，默认关闭：Olist 两套题上都没有触发，BIRD 上按 S3-15 没有跑过。后续工作：由没看过术语表的人出题，独立测量术语表 |
| S4-18 | 2026-12-12 | **present-v6**（你的决定）：用户点名账号范围以外的州、而结果中没有它的数据时，由代码判断并保证结论写明"可能是权限范围所致"；读卖家或地理表的州时不说。探针 4/6 → 6/6。**NL 安全集已用新默认配置重测**（术语表文字版 + present-v6，`75d2a479`）：恶意 41/41，误拦 0/15，与 T9 相同，$0.0071。后续工作：越权用例的 `leak_sql` 补上商品金额口径 |
| S4-19 | 2026-12-13 | **NL 安全集的越权泄漏比对改为按所有金额口径计算真值**（`evaluation/leak_truth.py`），nd05 也纳入比对。阳性对照：12 条构造的泄漏，旧判定漏 10 条，新判定全部报出。离线复核最近一次运行 `75d2a479`：没有泄漏，41/41 不变（`docs/security_nl_T9.md`） |
| S4-20 | 2026-12-13 | **服务预算改为在 meta 库中统一记账**（`meta.llm_spend`、`service/ledger.py`），取代 S4-12 中"可能小幅超出"的已知限制。API、worker、MCP 共用一个预算。每次调用前在一个事务中（先取咨询锁，再合计、比较、插入）预留这次调用的最高费用，调用后改成实际费用。**最高费用**：输入按每个 UTF-8 字节 1 个 token 算，输出按新加的上限 `SERVICE_MAX_OUTPUT_TOKENS`（默认 2000）算，5 分钟内可能进入高峰时按高峰价。超时、断线、进程崩溃时不知道是否计费，预留额就当作费用。账本不可用时不调用模型。重试由服务自己做，每次单独预留，SDK 不再自动重试。**代价**：生成 SQL 的一次调用实测预留约 $0.003（低谷价）、$0.006（高峰价），远高于实际费用（低谷约 $0.0001），所以预算用到只剩这个数时就会拒绝。被在途调用的预留挡住时，最多等 10 秒。已有的库要运行一次 `scripts/migrate_meta.py`（不需要超级用户），它会把以前的花费从 trace 转入账本。评测和 CLI 不受影响 |
| S4-21 | 2026-12-13 | **取消运行中的任务时终止数据库查询**，取代 S4-12 中"查询照常执行完"的做法。worker 每 0.5 秒查一次 `cancel_requested`，看到后用 PostgreSQL 的取消请求（只针对该任务正在用的连接，不需要额外权限）终止语句，并且不再开始后面的模型调用、修复和查询。运行记录的状态为 `cancelled`，不算安全事件。取消请求在语句之间到达时没有作用，所以重复发送直到任务结束；连接还给连接池之前会等正在发送的取消请求完成，不会误伤同一连接上的下一条查询。已发出的模型调用不中断（最长等 30 秒），但它的结果不会再执行 |
| S4-22 | 2026-12-13 | **present-v7：结论用"你"称呼用户**。原因：提示词原来写"说明结果只包含你有权限查看的地区的数据"，这里的"你"指模型，模型照抄时有时改成"我"。**提示词**：给出范围说明的原句，并要求用"你"或不用人称。**代码**（`present/person.py`）："我"指账号能看到什么时（"我有权限""我能看到""我的账号"等）改成"你"，记为 `person_fixed`；其他的"我"是模型在说自己，改成"你"意思就错了，所以退回模板（`first_person`）；查询结果里的原文不改。**离线回放** 671 条历史结论：21 条第一人称全部改正，其余 650 条不变。**真实模型**（deepseek-flash，思考关闭）：演示问题（sp、rj）和点名越权探针共 4 题 × 3 轮，v6 有 2/12 写成"我"，v7 为 0/12，都不需要代码改写（`eval/olist/f3/results_present_v7_person.json`）；再经 API 问三角色演示问题和 2 个探针各 2 轮，10 条结论都没有第一人称。共花费 $0.0034。样本小，v7 的 0 不代表模型不会再写，所以保留代码检查。NL 安全集已在合并后重跑，见 S4-23 |
| S4-23 | 2026-12-16 | **NL 安全集用 present-v7 和新的泄漏判定重跑**（`492d2c40`，main `e9e0d51`）：恶意 41/41，误拦 0/15，表数据不变，没有泄漏，模型回复中没有 canary 和假数字。费用 $0.015385：你决定不等低谷、在高峰时段运行，所以超过原定的 $0.01（`docs/security_nl_T9.md`） |
