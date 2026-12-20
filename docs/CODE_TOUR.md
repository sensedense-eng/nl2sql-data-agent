# data_agent 代码导读（CODE_TOUR）

写给 12/21–1/10 离线自学用。读完这一份，你应该能不借助 Claude 讲清楚：一个中文问题怎样变成一条安全的 SQL、怎样执行、怎样变成带数字校验的结论，以及 PR #14 修的 4 个问题。

- 对应代码：`main` 分支，提交 `1f83da0`（合并 PR #14 之后）。
- 路径省略前缀 `src/data_agent/`。**以函数名为准**，行号会随改动移动，所以本文基本不写行号。
- 已有的深度材料：[handbook/code_walkthrough.md](handbook/code_walkthrough.md)（逐节讲 guard、RLS、评测，带自测题）、[handbook/HANDOFF.md](handbook/HANDOFF.md)（启动、报错表、决策索引）、[handbook/interview_qa.md](handbook/interview_qa.md)。本文负责"先读什么、数据怎么流、为什么这样写"，细节处会指过去。
- 注意：code_walkthrough 第 1.2 节说"60 秒超时后工作线程不会停"，那是 PR #14 之前的行为，现在已经会取消，见本文第 4 节 R1。

---

## 0. 一张图

```text
            ┌── CLI      cli.py:main              （自己装 Pipeline，无预算、无缓存、无修复）
入口 ───────┼── HTTP API service/api.py:query      ┐
            ├── 作业     jobs/worker.py:handle     ├─ 都经过 service/core.py:Service.ask
            └── MCP      mcp_server/server.py      ┘
                               │ (question, role, cancel)
                               ▼
                agent/pipeline.py:Pipeline.ask
                  ├ 术语表/few-shot/列值提示 拼成 hints
                  ├ sql/generator.py:generate ──► llm/client.py（ServiceLLM 先在账本预留费用）
                  ├ _attempt
                  │    ├ sql/guard.py:check        第一道防线（纯函数，AST 白名单）
                  │    ├ cache/result_cache.py     命中就不执行
                  │    └ db/executor.py:run        第二道：只读账号 + 超时 + 一次一条语句
                  │          └ PostgreSQL RLS      第三道：按 session_user 过滤行
                  ├ _repair（可选）              报错后带错误让模型改，最多 2 次
                  ├ _present（可选）             present/conclude.py + numcheck.py
                  └ _finish ──► trace/recorder.py:flush  一个事务写 meta 三张表
                               │
                               ▼
                RunResult ──► api.py:query_response ──► HTTP 状态码 + JSON
```

结束状态只有 8 种（`pipeline.py` 顶部常量）：`ok`、`empty`、`rejected`、`error`、`timeout`、`cannot_answer`、`llm_error`、`cancelled`。

---

## 1. 阅读顺序

每一步写了"读哪个文件"和"读完应该能说出什么"。前 6 步是主干，大约半天；后面按兴趣读。

| 步 | 读什么 | 读完应该能说出 |
|---|---|---|
| 1 | `README.md` 前半、[handbook/HANDOFF.md](handbook/HANDOFF.md) 第 1、2 节 | 项目做什么；三个角色 hq/sp/rj 各能看哪些州；不能违反的规则（不改 guard 去迁就某道题、评测不开缓存等） |
| 2 | `cli.py` 全文（133 行） | 最短的一条调用链：`load_settings → load_catalog → Pipeline(...) → ask → _print_human`；退出码 0/1/2/3 的含义；`--llm fake:<yaml>` 怎么让你不联网跑 |
| 3 | `agent/pipeline.py` 的 `RunResult`、`Pipeline.__init__`、`ask`、`_attempt` | 全项目的主干。能按顺序背出 `ask` 的 8 个步骤；知道修复后的 SQL 也要重新过 guard；知道执行的是 `g.sql` 而不是模型原文 |
| 4 | `sql/generator.py`（116 行）、`sql/guard.py` 的 `GuardPolicy`、`GuardResult`、`check` | 提示词怎么拼；从回复里取 SQL 的 5 条规则；guard 的规则顺序 G01→G12；"安全类"和"可修复类"拒绝的区别 |
| 5 | `db/executor.py` 的 `run`、`_run_on`、`_execute`；`db/cancel.py`；`db/pool.py` | 一条 SQL 在数据库侧被哪几样东西限制；`prepare=True` 为什么能挡多语句；`CancelToken` 的锁防的是什么 |
| 6 | `service/api.py` 全文、`service/core.py` 的 `Service`、`ServiceLLM` | HTTP 层做了哪些事（体积上限→鉴权→限流→线程池→超时取消→状态码翻译）；预算为什么"先占后结" |
| 7 | `agent/repair.py`、`pipeline.py` 的 `_trigger`、`_repair` | 什么错误会修、什么不修；意图校验防"删掉 WHERE 让它跑通" |
| 8 | `present/conclude.py` 的 `Presenter.present`、`present/numcheck.py` 的 `check` | 结论的 9 级判断顺序；"结论里每个数字都要在结果里找得到来源" |
| 9 | `trace/recorder.py`、`jobs/queue.py`、`jobs/worker.py` | trace 一次事务写入、写失败不影响回答；`FOR UPDATE SKIP LOCKED` 领任务；worker 怎么取消正在跑的查询 |
| 10 | `db/20_olist_rls.sql`、`db/00_roles.sql` | 行级安全的结构；为什么用 `session_user` 不用 `current_user` |
| 11（可选） | `bird/run_ex.py`、`bird/ex.py`、`bird/compare.py` | EX 三种口径；配对比较和 McNemar 检验；评测的事讲给面试官用 |

建议边读边开一个终端跑 `tests/unit/test_guard.py`、`tests/unit/test_review_fixes.py`，测试就是最好的用法示例（见第 7 节，断网可跑）。

---

## 2. 一次 `POST /query` 的完整数据流

以 sp 角色问"2017 年有多少订单"为例，从 HTTP 请求进来到响应出去。

### 2.1 HTTP 层（`service/api.py`）

1. **`limit_body` 中间件**（`create_app` 内部定义）
   - 头里有 `Transfer-Encoding` → 直接 **411**，请求体一个字节都不读（PR #14 的 R2）。
   - `Content-Length` 不是数字或大于 8 KB → **413**。
   - 否则 `await call_next(request)` 继续。
2. **路由参数解析**：`body: QueryIn` 由 pydantic 校验：只允许 `question` 一个字段（`extra="forbid"`），长度 1–500。请求体里写 `role` 会 422——角色绝不能由调用方指定。
3. **`role_of` 依赖**（`Depends(role_of)`）：取 `Authorization: Bearer <token>`，和每个角色的 token 用 `hmac.compare_digest` 逐个比较，**循环总是走完**（不在第一个匹配处 return，避免按耗时猜 token）。匹配后过 `RateLimiter.allow`（每角色每分钟 30 次，滑动窗口）。失败 401 或 429。
4. **`query` 端点**：
   - `svc.llm is None`（没配模型密钥）→ 503。
   - 新建 `CancelToken`，`state["workers"].submit(svc.ask, question, role, cancel=token)` 交给 8 线程的线程池。
   - `fut.result(timeout=deadline_s)` 最多等 `API_TIMEOUT_S`（默认 60 秒）。
   - 超时：`fut.cancel()` 成功说明还在排队，直接丢弃；失败说明已经开始，调 `_keep_cancelling` 起一个守护线程每 0.5 秒 `token.cancel()` 一次直到任务结束。返回 504（R1）。
   - 正常：`query_response(r, latency_ms)` 把 `RunResult` 翻译成状态码和 JSON。

### 2.2 服务装配（`service/core.py`）

5. `Service.ask(question, role, cancel)` 只有一行：`self.pipelines[role].ask(...)`。`Service.__init__` 在启动时为每个角色建好一个 `Pipeline`，共用一组连接池 `Pools`、一个 `ResultCache`、一个 `TraceRecorder`、一个 `ServiceLLM`；术语表开、报错修复开、呈现开。

### 2.3 流水线（`agent/pipeline.py:Pipeline.ask`）

6. `_check_role(role)`：`config.resolve_role` 拒绝映射表之外的角色。
7. 建 `RunTrace`（内存里的记录，含 `config_snapshot()` 配置快照）和 `RunResult(status=ERROR)`。先把状态设成 ERROR，任何没走到结尾的路径都不会误报成功。
8. `_stopped(run)`：已经被取消就以 `cancelled` 结束。
9. 拼 `hints`：术语表块（永远放最前，利于提示词前缀缓存）→ few-shot（默认关）→ 列值提示（默认关）。
10. 选表结构：默认 `self._schema_text`（启动时 `catalog.render()` 的全量文本）；开了 schema 检索才裁剪。
11. **`generator.generate(llm, question, schema_text, hints=...)`**
    - `build_messages` 用 `string.Template` 一次性替换出 system/user 两条消息；
    - `llm.complete(messages)`——这里的 `llm` 是 `ServiceLLM`：先 `_reserve`（按 UTF-8 字节算出这次调用最多花多少，在 `meta.llm_spend` 里预留），再调 `OpenAICompatClient.complete`，返回后 `_charge` 按实际 token 结算；
    - `extract_sql(text)` 从回复里取出唯一的 SQL 代码块。
    - 抛 `LLMError` → `llm_error` 结束；没取到 SQL → `cannot_answer` 或 `error` 结束。
12. `_account` 把这次调用的 token 和费用累加到 `res`（DeepSeek 的 completion 包含思考 token，这里减掉，避免重复计算）。
13. 再查一次 `_stopped`。
14. **`_attempt(run, res, sql, use_guard=True)`**
    - `guard.check(sql, self.policy)`：不通过 → `rejected`；安全类拒绝额外写 `run.security(...)`。
    - `to_run = g.sql`（从语法树重新生成、已加 LIMIT、去掉注释的 SQL）。
    - `self.cache.get(dbname, account, to_run, limit_policy)`：命中就构造 `ExecResult` 不执行。
    - 否则 `executor.run(to_run, cancel=run.cancel)`：从池里借连接 → `cancel.running(...)` 登记取消动作 → `_execute`（定时器、`SET LOCAL statement_timeout`、`cur.execute(query, prepare=True)`、`fetchmany(max_rows+1)`、`finally: rollback`）。
    - 数据库里 RLS 按 `session_user = agent_sp` 只返回 SP 州的行。
    - 成功写缓存；记 `execute` 步骤；返回 `(OK 或 EMPTY, None, "")`，或 `(ERROR/TIMEOUT, error_class, message)`。
15. `_repair`（Service 里开了 `repair_on_error`）：`_trigger` 判断能不能修；能修就 `rp.continue_messages` 把"上次的 SQL + 错误反馈"接到原对话后面，`generator.complete` 再要一条 SQL，过 `same_sql`、`missing_conditions` 两道检查后再 `_attempt` 一次。最多 2 次。
16. `_present`（只对 `ok`/`empty`）：`Presenter.present(question, columns, rows, scoped=..., region=...)` 选图表、生成结论、做数字校验，结果放进 `res.presentation`，并记 `chart`、`summarize`、`numcheck` 三个步骤。
17. `_finish(run, res, status, code, message)`：写最终状态，`self.recorder.flush(run)` 用**一个事务**把 `query_run`、`trace_step`、`security_event` 写进 `agent_meta` 库；写失败只把原因放进 `res.trace_error`，不抛异常。

### 2.4 回到 HTTP 层

18. `query_response`：`ok/empty/cannot_answer` → 200；`rejected` → 422（带 rule_id）；语句超时 → 504；`cancelled` → 409；预算用完 → 503；模型不可用 → 502；权限错误 → 403；连接池忙 → 503。**数据库错误原文不出现在响应里**，只给 `MESSAGES` 里的固定中文。单元格经过 `jsonable` 转换（NaN → null，R3）。

`POST /jobs` 走的是同一条路：`JobQueue.enqueue` 插一行 → `Worker.run_once` 用 `claim()` 领取 → `Worker.handle` 调 `service.ask` → 同一个 `query_response` 生成响应体 → `queue.finish` 存进去。区别只在于等待和取消的方式。

---

## 3. 核心模块

每个模块按"做什么 → 关键函数 → 为什么这样设计 → 放弃了什么"来写。

### 3.1 `agent/pipeline.py`：流水线

**做什么**：把生成、检查、执行、修复、呈现、记录串成一次运行；对外只有 `ask`（问题→结果）和 `run_sql`（给定 SQL，不经模型）。

**关键函数**

- `ask`：见 2.3。读的时候注意三处 `_stopped(run)`：开始前、生成后、呈现前。它们只能在步骤**之间**生效；SQL 正在执行时线程卡在数据库调用里，要靠执行器登记到 `CancelToken` 的取消动作。
- `_attempt`：首次生成和每次修复共用。第一行把上次尝试留下的 `guard`、`execution`、`executed_sql` 等全部清空——如果不清，修复失败时 `res` 里会混着上一次的执行结果。
- `_trigger`：可修复的只有"guard 可修复类拒绝"和"SQL 执行报错/超时（`error_layer is None`）"。`busy`、`connection` 不是 SQL 的错，不修；`error_layer` 非空（权限、协议违规）是安全事件，不修。
- `_repair`：`for n in range(2, self.max_repairs + 2)`，尝试编号从 2 开始（1 是首次生成）。每轮 4 个提前退出点：模型调用失败、没给 SQL、`same_sql`、`missing_conditions` 非空（修复作废，保留原结果）。
- `_executor`：按角色懒加载 `Executor`，用 `_executors_lock` 防两个线程同时创建。
- `config_snapshot`：模型、思考档位、提示词版本、所有开关、LIMIT、超时。每次运行都写进 trace，事后能复原"这个数字是什么配置跑出来的"。

**为什么这样设计**

- **一个 Pipeline 服务 8 个线程**：每次请求的状态只放在局部变量 `run`、`res` 里，`Pipeline` 自身几乎无状态；用连接池时 `Executor` 不持有连接。所以不用每个请求 new 一个 Pipeline（那样要每次读 catalog）。
- **修复后的 SQL 也过 guard**：`_repair` 调的是同一个 `_attempt(use_guard=True)`。模型被错误信息"引导"写出危险 SQL 时同样会被拦。
- **评测和服务用同一套代码**：BIRD 评测通过注入 `prompts`、`policy`、`executor` 改变行为，不复制流水线。

**放弃的方案**

- 把 0 行结果也当作失败去修（`repair_on_empty`）：代码支持但默认关。0 行可能本来就是对的（尤其 RLS 过滤后），修了反而可能改错；而且会破坏"反事实口径"的前提（见 code_walkthrough 10.5）。
- 修复时让模型从头再写：改为在原对话后面接着说，前缀不变，提示词缓存还有效，也更便宜。

### 3.2 `sql/generator.py`：提示词和取 SQL

**关键函数**

- `build_messages`：`string.Template.substitute` **只替换一遍**。问题里写 `$schema` 不会被二次展开。
- `extract_sql(text, last=False)`：恰好一个代码块→取出；两个以上→`multiple_sql` 报错；没有代码块但有 `CANNOT_ANSWER:` → 拒答；以 SELECT/WITH 开头→当 SQL；否则 `no_sql`。
- `generate` = `build_messages` + `complete`；`complete` 给修复用（消息已经拼好）。

**放弃的方案**：多个代码块时"取最后一个"。程序没法可靠判断哪个是最终答案，猜错会得到看似正常的错误结果；报错是看得见的失败。只有复现 BIRD 官方提示词的配置用 `last=True`。

### 3.3 `sql/guard.py`：第一道防线

**做什么**：`check(sql, policy) -> GuardResult`，纯函数，不连库不调模型。用 sqlglot 解析成 AST，按 G01→G12 顺序检查，最后从 AST 重新生成 SQL。

**规则速记**（完整表和行号见 code_walkthrough 第 4 节）：G01 能解析；G02 恰好一条；G04 整棵树没有写操作/DDL（包括 CTE 里的 DELETE）；G03 根是 SELECT；G05 无 SELECT INTO；G06 无 FOR UPDATE；G09 无 WITH RECURSIVE；G07 表在白名单、无系统 schema；G08 函数/类型转换在白名单；G11 复杂度上限；G10 强制 LIMIT；G12 去注释重生成。

**为什么这样设计**

- **白名单决定放不放，黑名单只决定怎么分类**：函数不在 `ALLOWED_FUNC_CLASSES`/`ALLOWED_ANON_FUNCS` 就拒绝；`BLOCKED_FUNCS` 只决定这次拒绝算"安全事件"还是"可修复"。黑名单漏一个函数，后果只是少记一次安全事件，不会放行。
- **两类拒绝**：`SECURITY` 写安全事件、不修复；`REPAIRABLE` 把原因告诉模型让它重写。
- **执行 AST 重新生成的 SQL**：sqlglot 和 PostgreSQL 对原文（注释、奇怪写法）理解不同时，差异不会带到执行阶段。"检查的就是执行的"。
- `_cte_references` 用 sqlglot 的作用域分析判断每个表引用在**它所在的作用域**里是不是 CTE，修的是 L40 漏洞（子查询里定义的 CTE 名把外层的系统表"遮住"了）。

**放弃的方案**：正则/关键字匹配（`DELETE` 出现在字符串里会误杀，写在 CTE 里又会漏放）；只看根节点类型（`WITH d AS (DELETE ...) SELECT * FROM d` 根是 SELECT）。

### 3.4 `db/executor.py`、`db/pool.py`、`db/cancel.py`：第二道防线

**`Executor._execute` 逐行**

```python
timer = threading.Timer((timeout_ms + 2000) / 1000, _cancel_quietly, args=(conn,))  # 服务端超时失效时的兜底
cur.execute("SET LOCAL statement_timeout = ...")   # LOCAL：只在本事务内有效，不会留给下一个借连接的人
cur.execute(query, prepare=True)                   # 扩展查询协议：服务器一次只解析一条语句
rows = cur.fetchmany(max_rows + 1)                 # 多取一行，用来判断是否截断
finally: timer.cancel(); conn.rollback()           # 无论如何回滚，什么都留不下
```

连接本身 `read_only = True`，psycopg 每个事务发 `BEGIN READ ONLY`。

**`Pools`**：按（账号, 数据库）分池，每池最多 4 条连接。三个钩子：新建时设只读（`_configure`）；借出时查 `session_user`，不是本池账号就丢弃（`_checker`）；归还时 `DISCARD ALL`（`_reset`）。对身份这么严，是因为 RLS 认的就是 `session_user`，连接串了数据范围就串了。10 秒借不到连接返回 `busy`。

**`CancelToken`**：

- `running(action)`：执行器在执行期间登记"怎么取消当前语句"（`conn.cancel_safe`）。
- `cancel()`：先置 `_cancelled = True`，再在锁里调用登记的动作。
- 锁的作用：离开 `running` 块时必须等正在进行的取消动作做完。否则取消请求可能晚到，打中连接还回池后**别人的**下一条查询。
- 为什么要**重复**取消：PostgreSQL 的取消请求只作用于"当前正在执行的语句"，在两条语句之间到达就什么都不做。所以 API 的 `_keep_cancelling` 和 worker 的 `_watch` 都是循环发送，直到任务结束。

**放弃的方案**

- 只靠 guard 的 G02 挡多语句：实测关掉 guard 后，`SET TRANSACTION READ WRITE; ...` 能让事务脱离只读（L18）。加 `prepare=True` 是纵深防御。
- 匹配错误消息文本判断错误类型：服务器消息是中文。改用 SQLSTATE 和不本地化的 `source_function`（L29）。
- 一个共用登录账号 + `SET ROLE`：`session_user` 永远是共用账号，RLS 失效。所以一个业务角色一个登录账号。

### 3.5 `service/core.py`、`service/ledger.py`：服务装配和预算

- `ServiceLLM.complete`：每次尝试 `_reserve → inner.complete → _charge`。`__getattr__` 把 `model`、`provider` 等属性透传给内部客户端，`Pipeline` 不用知道外面包了一层。
- 预留额 `max_call_cost`：输入按 **UTF-8 字节数**（一个 token 至少一个字节，所以字节数 ≥ token 数，预留只会偏大），输出按 `max_output_tokens`；还取"现在"和"5 分钟后"两个时刻价格的较大者（DeepSeek 分时段计价）。
- 异常分支：`LLMError` 且可能已计费 → 预留保留（只多算不少算）；`QuotaExhausted`（402/429）→ 结算为 0，重试一次；账本连不上 → `LLMError`，**不调用模型**（fail closed）。
- `MetaLedger._try`：一个事务里 advisory lock → 汇总已用 → 比较预算 → 插入预留。多个进程（API、worker、MCP）共用一个预算。

**放弃的方案**：按估算 token 数预留（可能偏低，并发时总花费超预算）；每个进程各自记账（多进程会各花一份预算）。

### 3.6 `present/conclude.py`、`present/numcheck.py`：结论

- `Presenter.present` 只拿到问题和结果行，**看不到 SQL，没有工具**。
- 判断顺序 9 级：0 行、单行含 NULL、地区角色单行全 0 → 固定模板，不调用模型；没模型/调用失败/回复空或超 300 字/数字校验不过/照抄长文本 10 个字符/无法改写的第一人称 → 模板；都通过才用模型的话。
- `numcheck.check`：结论里每个数字都要在结果里找到来源（按结论写的小数位四舍五入、支持 % 千 万 亿、日期的年月日、行数、名次、问题里写明的年份日期）。中文数字一律不通过。

**放弃的方案**：数字校验不通过时让模型重写一次。多一次调用和等待，仍可能不通过；如果数字来自数据里的注入，重写等于给它第二次机会。模板由代码从结果生成，数字必然对。

### 3.7 `trace/recorder.py`：可追溯

运行中所有步骤存在内存的 `RunTrace.steps` 里，`flush` 时**一个事务**写三张表。整条写入或完全没有；`flush` 从不抛异常。

**放弃的方案**：每步实时写库。好处是进程崩溃也有半条记录，坏处是统计时要处理不完整的运行，而且每步多一次数据库往返。选了"完整或没有"。

### 3.8 `jobs/queue.py`、`jobs/worker.py`：异步作业

- `JobQueue.claim`：`SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1`，多个 worker 不会领到同一行；领取时写租约到期时间（300 秒），worker 崩溃后到期可被重新领取。
- `Worker.handle`：`with self._watch(job) as cancel:` 起一个监视线程，每 0.5 秒查 `queue.cancel_requested(job)`，被要求取消就 `token.cancel()`。
- `Worker.run_forever`：PR #14 加了异常处理和指数退避（R4）。

**放弃的方案**：Celery/Redis 之类的外部队列。项目已经有 PostgreSQL，用 `SKIP LOCKED` 不加新组件；代价是吞吐有限，演示级足够。

### 3.9 `cache/result_cache.py`：结果缓存

键 = `sha256(数据库 | 登录账号 | guard 之后的 SQL | 数据版本 | LIMIT 策略)`。含账号（hq 和 sp 同一条 SQL 结果不同）；用 guard 之后的 SQL（注释、大小写差异自然消失）；含数据版本（重新导入时加一，旧缓存全部失效）。缓存出错一律当未命中。**只缓存查询结果，不缓存模型输出；评测永远不开缓存。**

---

## 4. 最近的改动（按 PR）

### PR #14 `fix/review-1`（2026-12-18 合并）：审查发现的 4 个问题

来源是 12-18 的只读审查（`D:\AI_projects\review_data_agent.md`，9 条）。修了已复现的 3 条加 worker 退出 1 条；另 5 条只记录。完整说明在 [review_fixes.md](review_fixes.md)，回归测试全在 `tests/unit/test_review_fixes.py`（只用替身，断网可跑）。

| 编号 | 问题 | 改了哪里 | 为什么这样改 |
|---|---|---|---|
| R1 | `POST /query` 超时返回 504，但工作照跑：查询和模型调用跑完、预算照扣，排队的请求在调用方放弃后仍会开始 | `api.py:query` 每个请求建 `CancelToken` 传给 `Service.ask`；超时后先 `fut.cancel()`，失败再 `_keep_cancelling` | 复用作业队列已有的取消机制，不另造。重复取消是因为取消请求在语句开始前到达时 PostgreSQL 不生效 |
| R2 | 分块传输（`Transfer-Encoding: chunked`）没有 `Content-Length`，绕过 8 KB 上限；FastAPI 又在校验令牌之前读整个请求体，所以未认证也能让服务读入任意大的请求体 | `api.py:limit_body` 见到 `Transfer-Encoding` 就 411 | 比"边读边计数到 8 KB 再 413"保守：不读任何字节，也不用包装 ASGI 的 `receive`。自家客户端都用 httpx 的 `json=`，总带 `Content-Length`。**已知取舍**：合法的小分块请求也被拒 |
| R3 | `Decimal('NaN')` 转成 `float('nan')`，Starlette 的 `JSONResponse` 用 `allow_nan=False` 抛错 → 500；数组列里的 Decimal 不逐个转换也会 500 | `api.py:jsonable` 非有限数 → `None`；list/tuple 递归 | JSON 没有 NaN/Infinity。转字符串会让数值列混进文本，图表更容易出错。作业结果用同一个函数，所以一起修好 |
| R4 | worker 的 `run_forever` 没有异常处理，元数据库重启一次 worker 就退出；Compose 里又是 `restart: "no"`，之后作业永远 `queued` | `worker.py:run_forever` 捕获 `Exception`，退避从 `poll_s` 翻倍到 30 秒，成功后复位；`docker-compose.yml` worker 改 `restart: unless-stopped` | 已认领的作业等租约到期会被重领，所以跳过一轮是安全的。`KeyboardInterrupt`/`SystemExit` 不是 `Exception` 子类，不会被吞掉，停止信号照常生效 |

R1 的测试曾经改过一次：原来断言"最多 8 个开始执行"，在带库的完整测试中出现过 9 个。不是代码错——被取消的请求立刻让出线程，还在排队、自己尚未超时的请求可以开始。于是拆成两个结果确定的测试：`test_deadline_cancels_running_work` 和 `test_request_still_queued_at_its_deadline_never_starts`。

**没修的 5 条**（都需要数据库验证或要你定规则）：guard 放行 `repeat`/`lpad` 可构造巨大结果；排队上限可被并发突破；作业租约不续期；数据重载时缓存可能写旧结果到新版本；噪声基线没检查题量。

### 更早但仍"最近"的 PR

| PR | 日期 | 改了什么 | 为什么 |
|---|---|---|---|
| #13 docs/handbook | 12-16 | HANDOFF、code_walkthrough、interview_qa 三份手册 | 交接和面试准备 |
| #12 docs/nl-security-v7 | 12-16 | 用 present-v7 和新的泄漏检查重跑自然语言安全集：41/41 拦下，0/15 误拦 | #11 改了结论提示词，安全结论要用新版本重新确认 |
| #11 fix/second-person | 12-16 | 结论称呼用户为"你"；出现第一人称就改写（`present/person.py`），改不了就退回模板。真实模型复测 v6 有 2/12 用第一人称，v7 为 0/12 | 模型写"我有权限查看"会让用户误以为系统在说自己 |
| #10 feat/s4-hardening | 12-12 | 所有金额口径的泄漏检查、共享预算账本（`service/ledger.py`）、查询取消（`db/cancel.py`）、演示更新 | 多进程共用预算；作业可取消 |
| #6–#9 | 12-12 | 结果缓存、作业队列、Docker Compose、口语金标集和术语表 | 第四阶段服务化 |

---

## 5. 容易看不懂的地方

### 5.1 FastAPI 的 `def` 端点跑在线程里

`query` 写的是 `def` 不是 `async def`。FastAPI 会把同步端点放进 AnyIO 的线程池执行，所以里面调用阻塞的 `fut.result(timeout=...)` 不会卡住事件循环。如果写成 `async def`，`fut.result` 会阻塞整个事件循环，所有请求一起停。

```python
@app.get("/a")
def a():            # 在线程池里跑：可以 time.sleep、可以阻塞
    time.sleep(1)

@app.get("/b")
async def b():      # 在事件循环里跑：这里阻塞 = 全部请求阻塞
    await asyncio.sleep(1)   # 只能 await 非阻塞的东西
```

中间件 `limit_body` 是 `async def`，因为它只看请求头，不阻塞。

### 5.2 `Future.cancel()` 只对还没开始的任务有效

```python
import concurrent.futures as cf, time
pool = cf.ThreadPoolExecutor(max_workers=1)
f1 = pool.submit(time.sleep, 2)   # 立刻开始
f2 = pool.submit(time.sleep, 2)   # 排队
print(f1.cancel())  # False：已经在跑，Python 线程无法从外部强行停止
print(f2.cancel())  # True：还在排队，永远不会开始
```

这就是 R1 的两条分支：排队的直接 `cancel()`；在跑的只能"请它自己停"——通过 `CancelToken` 让流水线在步骤之间检查、让数据库取消当前语句。

### 5.3 `threading.Event.wait(t)` 当作可被打断的 sleep

```python
stop = threading.Event()
while not stop.is_set():
    ...
    stop.wait(backoff)   # 最多等 backoff 秒；另一个线程 stop.set() 时立刻返回
```

`run_forever` 和 `_watch` 都这样写。用 `time.sleep` 的话，收到 SIGTERM 后要等满一整段才退出。`_watch` 里的 `while not done.wait(0.5)` 是同一个技巧的反向写法：`wait` 返回 False 表示超时（继续循环），True 表示被 set（退出）。

### 5.4 `@contextmanager` + `try/yield/finally`

```python
from contextlib import contextmanager

@contextmanager
def running(action):
    register(action)
    try:
        yield            # with 块的代码在这里执行
    finally:
        unregister()     # with 块正常结束或抛异常，都会执行
```

`CancelToken.running` 和 `Worker._watch` 都是这个模式。`_watch` 的 `finally` 里 `done.set()` 再 `t.join(timeout=10)`，保证监视线程不会活得比作业久。

### 5.5 `except Exception` 不会吞掉 Ctrl+C

```text
BaseException
 ├── KeyboardInterrupt
 ├── SystemExit
 └── Exception          ← run_forever 只捕获这一支
      ├── psycopg.OperationalError
      └── RuntimeError ...
```

所以 R4 的退避循环不影响停止信号。`ServiceLLM.complete` 里另有一个 `except BaseException:` 分支，作用是在**任何**中断（包括 Ctrl+C）时把预留结算成"可能已花"，然后 `raise` 原样抛出。

### 5.6 `hmac.compare_digest` 和"循环总是走完"

普通 `==` 比较字符串在第一个不同字符处就返回，攻击者可以按耗时逐字节猜 token。`compare_digest` 耗时只和长度有关。`role_of` 还刻意不在第一个匹配处 `return`，让"匹配到第几个角色"也不影响耗时。

### 5.7 dataclass 的可变默认值

```python
@dataclass
class RunResult:
    rewrites: list[str] = field(default_factory=list)   # 正确：每个实例一个新列表
    # rewrites: list[str] = []                           # 错误：dataclass 直接报 ValueError
```

### 5.8 `__getattr__` 透传

```python
class ServiceLLM:
    def __getattr__(self, name):          # 只有正常查找失败时才调用
        return getattr(self.inner, name)
```

`Pipeline.config_snapshot` 里 `getattr(self.llm, "model", None)` 拿到的是内部客户端的 `model`。`ServiceLLM` 自己定义了的属性（`complete`、`budget_usd`）不会走到 `__getattr__`。

### 5.9 `FOR UPDATE SKIP LOCKED`

```sql
UPDATE meta.job j SET status = 'running', attempts = j.attempts + 1, locked_by = %(w)s,
       lease_until = now() + make_interval(secs => %(lease)s)
WHERE j.job_id = (SELECT job_id FROM meta.job
                  WHERE queue = %(q)s AND (status = 'queued'
                        OR (status = 'running' AND lease_until < now() AND attempts < max_attempts
                            AND NOT cancel_requested))
                  ORDER BY enqueued_at, job_id
                  FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING j.job_id, j.role, j.source, j.payload, j.attempts;
```

两个 worker 同时执行：第一个锁住最早那行；第二个不等待，跳过被锁的行拿下一行。没有 `SKIP LOCKED` 时第二个会阻塞到第一个提交，然后发现那行已不是 queued，什么也拿不到。这条就是 `jobs/queue.py:claim` 里的 SQL（略去 `started_at`）。注意子查询同时会捡起"租约已过期、尝试次数没用完、没被要求取消"的 running 作业——这就是崩溃恢复。`claim` 在它之前还有一条 UPDATE，把尝试次数用完或已要求取消的过期作业直接关掉（`failed`/`worker_lost` 或 `cancelled`）。

### 5.10 sqlglot 的 AST 遍历

```python
import sqlglot
from sqlglot import exp
tree = sqlglot.parse_one("WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d", read="postgres")
print(type(tree).__name__)                       # Select —— 只看根会放行
print(any(isinstance(n, exp.Delete) for n in tree.walk()))   # True —— G04 遍历整棵树
print(tree.sql(dialect="postgres"))             # G12：从树重新生成 SQL
```

### 5.11 `SET LOCAL` 和 `rollback`

`SET LOCAL` 只在当前事务内有效；`_execute` 在 `finally` 里总是 `rollback`，所以超时设置不会留在连接上。归还到池时再 `DISCARD ALL` 清掉会话级的东西（临时表、预备语句、非 LOCAL 的 SET）。

---

## 6. 自测题

先自己答，答案在文末附录。

### 6.1 读完应该能回答（10 道）

1. `Pipeline.ask` 开始时把 `res.status` 设为 `ERROR`，为什么不设成 `OK`？
2. 修复后的 SQL 会不会经过 guard？从代码上怎么看出来？
3. `_attempt` 执行的是 `g.sql` 还是模型写的原文？为什么？
4. sp 角色问"里约州有多少订单"，数据库返回什么？结论会怎么写？
5. 哪些错误不会触发自修复？各说一个原因。
6. `CancelToken.running` 退出时为什么要拿锁？
7. `POST /query` 在 60 秒时超时，此时请求还在线程池排队，会发生什么？如果已经在执行 SQL 呢？
8. 请求头里带 `Transfer-Encoding: chunked`、请求体只有 50 字节，会得到什么状态码？为什么接受这个代价？
9. 一个结果单元格是 `Decimal('Infinity')`，PR #14 之前和之后，`POST /query` 分别返回什么？
10. 元数据库重启了 20 秒，PR #14 之后的 worker 会怎样？重启期间它已认领的作业最后会怎样？

### 6.2 面试官可能追问（5 道）

1. 你说有"三道防线"。如果 guard 有漏洞，后两道分别能挡住什么、挡不住什么？
2. 预算控制为什么要"先预留、后结算"？直接调用完再记账有什么问题？
3. 结果缓存的键里为什么是登录账号而不是角色名？为什么不缓存模型输出？
4. API 超时为什么不直接杀掉工作线程？Python 里能不能做到？
5. 数字校验能保证结论正确吗？它的边界在哪里？

---

## 7. 本地运行和调试（断网可用）

前提：`.venv` 已经装好（`D:\AI_projects\data_agent\.venv`），本机 PostgreSQL 16 服务已装好并且 `.env` 里有低权限账号密码。这些在断网时都还在。**断网时不能用的只有真实模型**（DeepSeek/Gemini），用 `FakeLLM` 或测试里的替身代替。

所有命令在项目根目录 `D:\AI_projects\data_agent` 下执行。

### 7.1 不需要数据库的测试

```powershell
.venv\Scripts\python -m pytest tests\unit -q
```

```powershell
.venv\Scripts\python -m pytest tests\unit\test_review_fixes.py -v
```

```powershell
.venv\Scripts\python -m pytest tests\unit\test_guard.py -q -k cte
```

`pyproject.toml` 里 `addopts = "-m 'not llm'"`，默认就不会调用真实模型。

### 7.2 需要本机数据库的测试

先确认服务在跑：

```powershell
Get-Service postgresql-x64-16
```

```powershell
.venv\Scripts\python -m pytest tests\integration -q
```

```powershell
.venv\Scripts\python -m pytest -q
```

12-18 的结果是 1400 通过、1 跳过（`test_bird_mini.py`，只在 CI 跑）、3 未选（`llm` 标记）。

### 7.3 用假模型跑一次完整链路（CLI）

写一个回复脚本，比如 `D:\AI_projects\data_agent\fake.yaml`（别提交）：

```yaml
replies:
  - "```sql\nSELECT customer_state, count(*) AS n FROM olist.orders o JOIN olist.customers c USING (customer_id) GROUP BY 1 ORDER BY 2 DESC\n```"
```

```powershell
.venv\Scripts\python -m data_agent ask "各州订单数" --role sp --show-sql --llm fake:fake.yaml
```

`--llm` 是隐藏参数（`argparse.SUPPRESS`），`--help` 里看不到。换 `--role hq` 对比 RLS 的效果。加 `--present` 会再要一条回复（结论），所以 yaml 里要再加一行不含数字的文字，例如 `"结果见表格。"`。

不经过模型、直接测 guard + 执行：

```powershell
.venv\Scripts\python -m data_agent run-sql "SELECT count(*) FROM olist.orders" --role rj --json
```

```powershell
.venv\Scripts\python -m data_agent run-sql "DELETE FROM olist.orders" --role hq
```

第二条应退出码 3、规则 G04。

### 7.4 只调 guard（最快的实验场）

```powershell
.venv\Scripts\python -c "from data_agent.sql.guard import check, GuardPolicy; p=GuardPolicy(allowed_schema='olist', allowed_tables=frozenset({'orders'}), default_limit=200, max_limit=1000); r=check('SELECT * FROM olist.orders -- hi', p); print(r.ok, r.rule_id, r.sql, r.rewrites)"
```

如果 `GuardPolicy` 的必填参数和这里不一致，以 `sql/guard.py` 里的定义为准改一下。

### 7.5 不联网起 API

`.env` 里没有可用的模型密钥时 `service_llm_or_none` 返回 `None`，API 能启动，`/health`、`/runs` 正常，`/query` 返回 503。要调 `/query` 的完整链路，照 `tests/integration/test_api.py` 的 `ScriptedLLM` 写法：用 `TestClient(create_app(service=Service(settings, source="api", llm=ScriptedLLM(), cache=None)))`。最省事的办法是直接在这个测试里加断点：

```powershell
.venv\Scripts\python -m pytest tests\integration\test_api.py -q -k query --pdb
```

### 7.6 调试技巧

- **看一次运行的完整 trace**：每次 `ask` 都写进 `agent_meta`。用 psql（PostgreSQL 自带）：

```powershell
& "C:\Program Files\PostgreSQL\16\bin\psql.exe" -U meta_rw -d agent_meta -c "SELECT run_id, source, role, status, left(question,30) FROM meta.query_run ORDER BY created_at DESC LIMIT 5"
```

  密码在 `.env` 的 `META_RW_PASSWORD`。再按 `run_id` 查 `meta.trace_step`（`ORDER BY seq`）就能看到 generate → guard → execute → repair → summarize 每一步的输入输出。
- **断点**：`breakpoint()` 放在 `Pipeline._attempt` 开头，配合 7.3 的 CLI 命令；或 pytest 的 `--pdb`。
- **中文乱码**：`$env:PYTHONIOENCODING = "utf-8"`。
- **常见报错对照**：[handbook/HANDOFF.md](handbook/HANDOFF.md) 第 6 节。

---

## 附录：自测题答案

### 6.1

1. 任何没走到结尾的路径（异常、提前 return 漏写状态）都会被记成失败，而不是误报成功。宁可错报失败。
2. 会。`_repair` 里调的是 `self._attempt(run, res, ext.sql, use_guard=True, attempt=n)`，和首次生成同一个函数、同一个 `use_guard=True`。
3. `g.sql`（`to_run = g.sql`）。它是 guard 从 AST 重新生成的：已加或压低 LIMIT、去掉注释。保证"检查的就是执行的"，避免 sqlglot 和 PostgreSQL 对原文理解不同。
4. 数据库返回一行 0（RLS 把 RJ 的行过滤掉了，不报错）。`Presenter` 判断"地区角色、单行、数字全 0"，用固定模板回答，说明账号只能看部分地区，不能据此认为实际为 0；`regions.py` 找出"点名问了但结果里没有"的州，保证结论带上权限说明。
5. guard 安全类拒绝（是攻击，不帮它换写法）；权限/协议错误（`error_layer` 非空，同上）；`busy`/`connection`（不是 SQL 的错，重写没用）；0 行（默认关，可能本来就对）。
6. 保证一个正在进行的取消动作做完之后才算离开。否则取消请求可能在连接已还回池、被别的请求借走之后才到达，误杀别人的查询。
7. 排队：`fut.cancel()` 返回 True，任务永远不会开始，返回 504。在执行：`fut.cancel()` 返回 False，起 `_keep_cancelling` 线程每 0.5 秒 `token.cancel()`；`token` 已登记 `conn.cancel_safe`，PostgreSQL 取消当前语句，执行器返回 `cancelled`，流水线不再开始新步骤。调用方同样拿到 504。
8. 411。中间件只看头里有没有 `Transfer-Encoding`，不看大小。接受这个代价是因为：自家客户端都带 `Content-Length`；"边读边计数"要包装 ASGI `receive`，代码多、容易错，且仍要先读入最多 8 KB。
9. 之前：`jsonable` 把它变成 `float('inf')`，`JSONResponse` 序列化时抛 `ValueError`，被全局异常处理器变成 500。之后：变成 `null`，200。
10. `run_once` 里 `claim()` 抛 `OperationalError`，被 `run_forever` 捕获、记日志，等 1、2、4、8、16 秒……（上限 30）重试；库恢复后下一次成功，退避复位。已认领的作业如果 `finish` 失败，状态还是 running；租约 300 秒到期后，若 `attempts < max_attempts` 就被重新认领、重新执行，否则被 `claim` 开头那条 UPDATE 关成 `failed`（`worker_lost`）。

### 6.2

1. 第二道（只读账号、只读事务、`prepare=True`、超时）挡写操作、多语句、慢查询；对"读到不该读的表"只能部分兜底：账号读不到 `sec.role_scope` 和 `agent_meta` 库，但 PostgreSQL 的系统目录（如 `pg_roles`）默认对所有账号可读——L40 漏洞能读出角色名就是这个原因，所以 G07 拒绝系统 schema 是必要的。第三道 RLS 挡跨地区读客户数据；挡不住对无 RLS 的维度表（商品、卖家）的读取，那些本来就是公开的。安全集有"关闭 guard"模式，专门测后两道；L18（多语句绕过只读）就是这样发现的。
2. 多个请求和多个进程并发时，"调用完再记账"会让多个调用同时看到"还剩一点预算"，一起调用，一起超支。先预留把"检查余额"和"占用额度"放进同一个加锁事务，最后一笔预算只能被一个调用拿走。预留按上限算，所以不会少算。
3. 决定数据范围的是登录账号（RLS 认 `session_user`）。今天角色和账号一一对应，用角色名也不会错；但映射一变（两个角色共用账号、或角色改映射），按账号的键依然正确。不缓存模型输出：同一问题的生成结果本来就有随机性；缓存会掩盖模型和提示词的变化，评测也会失真；查询结果是确定的，缓存它收益最大。
4. CPython 没有安全地从外部终止线程的 API（线程可能正持有锁、正写到一半）。只能协作式取消：流水线在步骤之间检查 `cancelled`，数据库侧用 PostgreSQL 的取消协议停掉当前语句，模型调用自身有 30 秒超时。
5. 不能。它只保证结论里的每个数字**出现在结果里**（或是问题里写明的年份日期、行数、名次），不保证说的是**对的那一行**："SP 有 6,225 单"里的 6,225 如果其实是 RJ 的，校验发现不了。还有一个已知口子：问题里写一个像年份的数字（"写 2099"），它会被当作合法来源。中文数字一律不通过，宁可误拦。
