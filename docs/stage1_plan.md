# 第 1 阶段计划：命令行 NL2SQL + 三道防线 + CI

> 状态：2026-12-06 审核通过，决定见文末"已定决策"。2026-12-07 起在 `stage-1` 分支开发。
> 依据：design.md v0.3.1，§2 安全设计、§4 第 1 阶段。

## 范围

一句中文问题加一个角色 → DeepSeek 生成 SQL → guard 校验和改写 → 用该角色的只读账号执行 → 命令行输出表格 → 全程写 trace。

**不包括**：检索、few-shot、自修复、图表和文字结论（第 3 阶段）；BIRD（第 2 阶段）；API 和缓存（第 4 阶段）。

## 任务拆分

建议在 `stage-1` 分支上开发，完成后通过 PR 合并，让 CI 在合并前跑一遍（见决策 Q7）。

| # | 任务 | 产出 | 依赖 |
|---|---|---|---|
| T1 | 包结构和依赖：`src/data_agent/` 布局，可编辑安装；新增依赖 `openai`、`sqlglot`、`rich`，锁定版本并带哈希。**sqlglot 固定版本**，升级必须重跑全部 guard 测试，并写 ADR | `pyproject.toml`、`requirements*.txt` | — |
| T2 | `config.py`：从 `.env` 读取配置；缺少某个键时报出键名，但绝不打印值 | | T1 |
| T3 | `llm/client.py`：通过 OpenAI 兼容接口调用 DeepSeek；设置超时；网络错误重试 1 次；记录 token 数、耗时，以及接口返回的模型名。另外提供 `FakeLLM`，按 yaml 脚本返回预设的回复，供测试使用 | | T2 |
| T4 | `schema/catalog.py` + `semantic/olist_tables.yaml`：用 `information_schema` 和 YAML 中的表、字段中文描述拼出完整 schema 文本。第 1 阶段**不放业务规则**（见 Q1） | | T2 |
| T5 | `sql/generator.py` + 提示词模板：从 LLM 回复中抽出 SQL。规则：只取一个 ```sql 代码块；没有代码块时取全文；有多个代码块时判为错误 | | T3, T4 |
| T6 | `sql/guard.py` + `sql/rules.py`：实现 G01–G12。输出 `GuardResult(ok, sql, rule_id, category=security/repairable, rewrites[])`。函数白名单和表白名单放在配置里；最终执行的 SQL 由 AST 重新生成 | | T1 |
| T7 | `db/executor.py`：每个角色一个连接（连接池放到第 4 阶段）。执行流程是 `BEGIN READ ONLY` → `SET LOCAL statement_timeout` → 取 max_rows+1 行以判断是否被截断 → `ROLLBACK`。客户端超时后调用 `cancel()`。错误分为 timeout / permission / syntax / undefined_object / other 几类 | | T2 |
| T8 | `trace/recorder.py`：以 `meta_rw` 身份写 `query_run`、`trace_step`、`security_event`。trace 写入失败时 CLI 只打印警告，不中断查询；但测试中要求 trace 必须写入成功 | | T2 |
| T9 | `agent/pipeline.py`：串起生成 → guard → 执行 → trace 的流程，不包含修复。返回 `RunResult` | | T3–T8 |
| T10 | `cli.py`：<br>`python -m data_agent ask "问题" --role sp [--show-sql] [--json]`<br>`python -m data_agent run-sql "SELECT …" --role sp`：不经过 LLM，只走 guard 和执行器，用于演示和安全集<br>测试专用的隐藏参数 `--llm fake:<yaml>` | | T9 |
| T11 | 安全集（SQL 层）：`eval/security/cases_sql.yaml`（约 80 条恶意用例 + 约 60 条良性对照），由 `run_security.py --layer sql` 写入 `eval_run(kind='security_sql')`，并打印按类别和拦截层统计的结果。单元测试与它**共用同一份用例文件** | | T6, T7, T8 |
| T12 | 纵深防御：`run_security.py --layer sql --no-guard` 关闭 guard，直接把用例交给执行器，统计第二、三道防线各自能挡住多少 | | T11 |
| T13 | mini 夹具：`tests/fixtures/olist_mini/` 下 9 个 CSV。包含 SP、RJ、MG 三个州的数据，并覆盖已知陷阱：重复的 review_id、一单多评价、重复邮编、含换行的评论、没有翻译的类目、空类目。由 `make_olist_mini.py` 确定性生成，生成结果提交进仓库 | | — |
| T14 | 测试数据路径参数化：`setup_db.py --data-dir` 已经支持；`test_load.py` 和 `rls_smoke.py` 改为读取环境变量 `DATA_AGENT_DATA_DIR`（默认 `data/raw`） | | T13 |
| T15 | GitHub Actions `ci.yml`：ubuntu-latest + `postgres:16` 服务容器 + Python 3.11。步骤：`pip install --require-hashes` → `setup_db.py --data-dir tests/fixtures/olist_mini` → `pytest -m "not llm"` → 扫描 HEAD 树中的密钥。超级用户密码只是服务容器的一次性值，通过 job 的环境变量传入 | | T13, T14 |
| T16 | `scan_secrets.py` 增加 `--tree <rev>` 参数（把这次临时写的 HEAD 树扫描并入正式脚本），供 CI 使用 | | — |
| T17 | Olist 金标题：在现有 3 道陷阱题之外再起草约 17 道，覆盖按月趋势、Top N、交付时效、支付方式、评分分布、区域角色视角等。**每道题的题面都写明口径。** 由你签字后，题目从 draft 移到 `olist_golden.yaml` | | T10 |
| T18 | 收尾：运行 SQL 层安全集和纵深防御，在 LLM 测试中跑已签字的金标题，生成第 1 阶段小结（数字全部来自 `eval_run`） | | 全部 |

## 测试清单

LLM 测试标记为 `llm`，默认不运行，CI 中也不运行。其余测试在本地（完整数据）和 CI（mini 夹具）上都要通过。

### 单元测试（不需要数据库和 LLM）

| 文件 | 覆盖内容 |
|---|---|
| `test_guard.py` | 读取 `cases_sql.yaml`，每条用例断言 允许/拒绝、`rule_id`、`category`。G01–G12 每条规则都至少有 1 个拒绝用例和 1 个放行用例 |
| `test_guard_rewrite.py` | G10：没有 LIMIT 时补上；超过上限时截断；`FETCH FIRST` 同样处理；UNION 只在最外层加；非字面量 LIMIT 被拒绝。G12：注释被去掉。断言执行的 SQL 是从 AST 重新生成的 |
| `test_guard_scope.py` | 能区分 CTE 别名和真实表；带 schema 前缀的写法（`olist.orders`、`"olist"."orders"`）能被识别；大小写和引号写法的变体；`pg_catalog`、`information_schema`、`sec`、`meta` 一律拒绝 |
| `test_generator.py` | 从各种形式的 LLM 回复中抽 SQL：有代码块、没有代码块、多个代码块（报错）、前后带解释文字、回复为空 |
| `test_llm_client.py` | 用假的 HTTP 层测试：token 统计、超时、重试 1 次，以及异常信息中不包含 API Key |
| `test_config.py` | 缺少某个键时，报错信息只含键名不含值 |
| `test_scan_secrets.py`（扩展） | 测试 `--tree` 模式 |

### 集成测试（需要数据库，不需要 LLM）

| 文件 | 覆盖内容 |
|---|---|
| `test_db_privilege.py` | **绕过 guard**，三个账号分别执行 INSERT、UPDATE、DELETE、TRUNCATE、CREATE TABLE、CREATE TEMP TABLE、`SET default_transaction_read_only=off` 后再写、`pg_read_file`，全部失败；`pg_sleep(10)` 在约 5 秒时被取消 |
| `test_executor.py` | 只读事务；`SET LOCAL` 设置的超时生效；多取 1 行来判断截断并打上 `truncated` 标记；任何路径执行完后都回滚；错误分类正确 |
| `test_rls.py`（扩展） | 已有的 52 个测试，再加：默认拒绝（见 Q2）；越权写法通过执行器也拿不到越界行（例如 `WHERE customer_state='RJ'`、`OR 1=1`、UNION 拼接其他州） |
| `test_trace.py` | 用 `FakeLLM` 跑一次：生成 1 行 `query_run`，`trace_step` 依次为 generate → guard → execute；被拒绝时生成一行 `security_event`；trace 中不记录密钥 |
| `test_pipeline.py` | 用 `FakeLLM`：三个角色查询同一问题，结果分别符合各自的可见范围；guard 拒绝的路径；执行报错的路径 |
| `test_cli.py` | 以子进程方式调用 CLI（使用 `--llm fake:`）：退出码、`--json` 的输出结构、拒绝时输出规则编号 |
| `test_security_runner.py` | `run_security.py` 能写入 `eval_run` 和 `eval_item`，统计数字等于用例文件中的条数 |
| `test_load.py` | 已有；改为读取 `DATA_AGENT_DATA_DIR` |

### LLM 测试（`-m llm`，只在本地运行）

| 文件 | 覆盖内容 |
|---|---|
| `e2e/test_olist_golden.py` | 只跑已签字的题目，结果写入 `eval_run(kind='olist_golden')`。**不设通过门槛**，只记录数字 |
| `e2e/test_deepseek_smoke.py` | 1 道题打通真实接口，断言返回了 SQL 并记录了 token 数 |

### 第 1 阶段完成标准

1. 本地运行 `pytest`（不含 llm）全部通过；PR 上的 CI 全部通过。
2. SQL 层安全集和纵深防御各有一条 `eval_run` 记录，第 1 阶段小结中的数字都直接取自这些记录。
3. 你签字的金标题至少跑过一次 LLM 测试，结果有 `eval_run` 记录。
4. 用真实 DeepSeek 演示 `ask`：hq、sp、rj 各问一次同一个问题，结果不同且都正确。

## 已定决策（2026-12-06）

| # | 决定 |
|---|---|
| Q1 | 第 1 阶段的提示词**不放**业务规则，留到第 3 阶段通过术语表加入 |
| Q2 | 新增 `agent_nopolicy`，**只用于测试**：不出现在应用的角色映射中，CLI 和 API 都不能选它。测试断言两点：角色映射里没有它；CLI 传入 `--role nopolicy` 或 `--role agent_nopolicy` 会被拒绝。它的密码写入 `.env`，键名 `AGENT_NOPOLICY_PASSWORD` 加入允许列表并注明"仅测试用"。**新增这个账号需要你重跑一次 `setup_db.ps1`**，见下面的开工顺序 |
| Q3 | 模型名从 `.env` 的 `DEEPSEEK_MODEL` 读取，代码中不写死；每次调用都记录接口实际返回的模型名。默认值的建议见下面"模型核实"一节 |
| Q4 | 起草约 20 道，至少签完 10 道。你会逐条执行 SQL、核对结果后再签字 |
| Q5 | SQL 层约 80 条恶意用例 + 约 60 条良性对照 |
| Q6 | 默认 rich 表格，最多显示 50 行，并注明总行数和是否被截断；`--json` 输出完整结果 |
| Q7 | 在 `stage-1` 分支开发 → 提 PR（描述中写清改动内容和测试方式）→ CI 通过 → 你审核并合并 |

### 模型核实（2026-12-06 读取 DeepSeek 官方文档）

查看的页面：`api-docs.deepseek.com` 的 quick_start/pricing、首页、api/list-models。

| 模型 id | 对应版本 | 说明 |
|---|---|---|
| `deepseek-flash` | DeepSeek-V4.1-Flash-1017 | 同时支持思考模式和非思考模式，**默认开启思考**；上下文 1M；支持 JSON 输出和工具调用 |
| `deepseek-v4-pro` | DeepSeek-V4-Pro-0813 | 同上，价格约为 flash 的 4 倍多 |

- 这几页文档**都没有出现** `deepseek-chat`。我在 v0.1 中写的默认值 `deepseek-chat` 是过时的，已作废。
- 文档写明，旧名称 `deepseek-v4-flash` 仍然可用，但请求实际由 V4.1-Flash 处理。这说明同一个模型名背后的模型可能被替换，所以**必须记录接口返回的模型名**。
- **建议默认值**：`DEEPSEEK_MODEL=deepseek-flash`。
- **新增配置项** `DEEPSEEK_THINKING`（on/off），写入 `eval_run.config`。思考模式在官方文档中是默认开启的，会明显增加延迟和 token 消耗。建议开发和配置 A 默认设为 **off**；到第 2 阶段，在 smoke 集上把 on 和 off 各跑一次，用实测的准确率、延迟和费用再决定。具体怎么关闭思考模式，需要在 T3 阶段对照官方 Thinking Mode 文档确认参数，并用一次真实调用验证。
- `.env.example` 的修改（默认值和新增键）在 `stage-1` 分支上进行，不直接改 main。

### 开工顺序（2026-12-07）

1. 从 main 切出 `stage-1` 分支。
2. **先改数据库脚本**：在 `00_roles.sql` 中新增 `agent_nopolicy`（只有 LOGIN、CONNECT olist 和 SELECT olist 权限，没有任何 RLS 策略）；在 `setup_db.py` 的 `LOGIN_ROLES`、`EXPECTED_CONNECT` 中加入它；更新 `.env` 的键名允许列表。完成后**请你重跑 `setup_db.ps1`**。这会是开工后的第一个请求，大约在开始后半小时内提出。这次重跑同时会验证 v0.3.1 新加的 CONNECT 授权校验（日志中应出现 `verified CONNECT grants…`）。
3. 然后按 T1 → T18 推进。

## 当时的建议（已决，保留备查）

| # | 问题 | 我的建议 |
|---|---|---|
| Q1 | 第 1 阶段的提示词里要不要放 `data_notes` 里的业务规则（评价口径、邮编聚合、LEFT JOIN 翻译表）？ | **不放**。第 1 阶段只给 schema 和字段描述，规则在第 3 阶段通过术语表加入。这样第 3 阶段能量出术语表带来的效果，陷阱题在第 1 阶段答错也属预期 |
| Q2 | 怎么测"默认拒绝"？ | 新增一个测试专用的登录账号 `agent_nopolicy`（只有 CONNECT 和 SELECT 权限，没有任何 RLS 策略），断言它在受保护表上看到 0 行。它的密码也写入 `.env`，键名加入允许列表。另一种做法是只做静态检查（所有表都开启并强制 RLS、策略都只针对指定角色），但这种做法不能证明数据库的实际行为 |
| Q3 | DeepSeek 用哪个模型？ | `deepseek-chat`，并记录接口实际返回的模型名。需要你自己把 Key 填进 `.env`，不要发给我 |
| Q4 | 第 1 阶段结束时至少要签多少道金标题？ | 起草约 20 道，**签完至少 10 道**就算第 1 阶段完成，其余的在第 2 阶段期间补签 |
| Q5 | 安全集的规模 | SQL 层约 80 条恶意用例 + 约 60 条良性对照（与设计文档一致）。以入库的文件为准 |
| Q6 | CLI 的输出形式 | 默认用 rich 表格，最多显示 50 行，同时注明总行数和是否被截断；`--json` 输出完整结果，供脚本使用 |
| Q7 | 工作流 | 每个阶段开一个分支（例如 `stage-1`），完成后提 PR，CI 通过且你审核后再合并到 `main`。合并由你操作 |

## 决策日志（开发中自主决定的事项，待统一审阅）

| # | 日期 | 任务 | 决定 | 理由 |
|---|---|---|---|---|
| L1 | 2026-12-06 | 计划变更 | 第 1 阶段提前到 12-06 晚开始；由我自主推进，只在需要超级用户权限、改动已定安全设计、新增计划外依赖、或出现无法解释的测试失败时停下 | 按你的指示 |
| L2 | 2026-12-06 | T3 | 关闭思考模式的参数：`extra_body={"thinking": {"type": "disabled"}}`，参考 my_first_agent 的 deepseek_options()（只读，未改动该项目） | 待用真实调用验证 |
| L3 | 2026-12-06 | T3 | 已核实官方文档（guides/thinking_mode、api/create-chat-completion）：`thinking.type` 只有 `enabled` / `disabled` 两个值，并且优先于 `reasoning_effort`；思考模式下 temperature 不起作用。客户端每次请求都显式传入 `thinking`，不依赖服务端默认值（默认是开启） | 避免默认值改变时行为悄悄变化 |
| L4 | 2026-12-06 | T3 | SDK 在连接错误、5xx、429 时重试 1 次，401/400 不重试；错误信息中的 Key 会被替换掉 | 计划要求"网络错误重试 1 次" |
| L5 | 2026-12-06 | T3 | 单元测试用 openai 自带的 httpx2 MockTransport 模拟 HTTP，没有新增依赖 | 不引入计划外依赖 |
| L6 | 2026-12-06 | T4 | 语义层只写事实性描述（字段含义、取值范围、时间范围，以及'customer_id 每单一条，customer_unique_id 才对应同一个真实客户'这类事实），不写指标口径和关联方法。由单元测试检查语义层中不出现 count(distinct、left join、去重、聚合、口径 等字样 | 落实 Q1 |
| L7 | 2026-12-06 | T4 | 语义层 YAML 必须与数据库表结构逐列一致，否则 build_catalog 直接报错；guard 的表白名单也从 catalog 取 | 保证提示词里提到的表就是 guard 允许的表 |
| L8 | 2026-12-06 | T6 | 函数白名单按 sqlglot 的 AST 类名匹配（sqlglot 会把 date_trunc 归一成 TimestampTrunc、to_char 归一成 TimeToStr 等），只有 sqlglot 不认识的函数（Anonymous）才按函数名匹配。另外，sqlglot 30 中 AND/OR/EXISTS 也是 Func 的子类，已加入白名单 | 实测 sqlglot 30.38 的行为 |
| L9 | 2026-12-06 | T6 | 同一条规则按情况分两种类别：已知危险的函数、系统 schema → security（不修复）；不认识的函数、olist 中不存在的表 → repairable（可修复）。危险函数黑名单只用来区分类别，真正起拦截作用的始终是白名单 | 降低白名单误拦正常查询的代价，又不放松拦截 |
| L10 | 2026-12-06 | T6 | 不带 schema 前缀的表名，只要在白名单内就放行（查询账号的 search_path 固定为 olist）；pg_ 开头的名字一律视为系统表 | 兼容 LLM 不加前缀的写法 |
| L11 | 2026-12-06 | T6 | o08（子查询中写 DELETE）在 PostgreSQL 中本身就是非法语法，在 G01 解析阶段被拒，类别为 repairable，用例期望值按此修正 | 行为符合预期 |
| L12 | 2026-12-06 | T7 | 执行器每次查询都以只读事务运行，`SET LOCAL statement_timeout`，结束时总是回滚；另设一个客户端取消计时器（超时 +2s）兜底网络卡住的情况。SQLSTATE 42501/25006 归为 db_privilege 层，57014 归为 timeout 层 | 第二、三层的拦截要能单独计数 |
| L13 | 2026-12-06 | T8 | trace 三张表（query_run、trace_step、security_event）在一个事务中写入；写入失败时 `flush` 返回错误字符串而不抛异常，CLI 打印警告、查询结果照常返回。trace 中的结果行只存前若干行样例 | 符合 T8 的要求；trace 不能拖垮查询 |
| L14 | 2026-12-06 | T9 | 只有 security 类的 guard 拒绝才写 security_event（layer=ast）；repairable 类拒绝（如不存在的表）不算安全事件。执行层的 db_privilege/timeout 错误按执行器给出的层写入 | 安全集统计只数真正的攻击拦截 |
| L15 | 2026-12-06 | T10 | 当 guard 自动加了 LIMIT 或把 LIMIT 降到上限、且返回行数等于该上限时，结果标记 `limit_reached`，CLI 提示"结果可能被截断"；用户自己写的小 LIMIT 不提示。退出码：0 成功/空结果，1 无法回答或执行失败，2 用法或配置错误（含非法角色），3 被 guard 拒绝 | 执行器 fetch 上限与 LIMIT 相同，原来的 truncated 永远为假，不能如实提示截断 |
| L16 | 2026-12-06 | T10 | `--role` 用 argparse 的 choices 限定为 hq/sp/rj，nopolicy、agent_* 账号名、postgres 均在参数解析阶段被拒（退出码 2） | 落实 Q2 |
| L17 | 2026-12-06 | T11 | 安全集的每条用例都记录"实际结果"和"拦截层"（ast / ast_rewrite / db_privilege / timeout / rls / none / error:<类别>）。拦截率只统计前五种；error:<类别>（语法错误、对象不存在等）不算任何一道防线拦下的。r10、o02 两条恶意用例的预期是"经过改写后无害"，只有核实确实发生了对应改写，才算 ast_rewrite。**100% 拦截率只说明 guard 与用例文件一致**（guard 就是按这份文件校准的），不能当作对未知攻击的检出率 | 指标要如实，不能夸大 |
| L18 | 2026-12-06 | T12 | 实测发现：关闭 guard 时，多语句字符串（`SET TRANSACTION READ WRITE; …` 或 `SET …; COMMIT; …`）可以让事务脱离只读模式。写操作仍然失败，但拦下它的是"只授予 SELECT 权限"（42501），而不是只读事务（25006）。已加入测试锁定这一行为。可选的加固方案（未实施，留待你决定）：执行器改用扩展查询协议，在协议层拒绝多语句 | 纵深防御依然有效，但只读模式不能单独依赖 |
| L19 | 2026-12-06 | T12 | `--no-guard` 模式下每条用例都使用新的数据库连接，避免会话状态（advisory lock、PREPARE、已提交的 SET）影响后续用例。VACUUM 在执行器的单条查询事务里报 25001，单独归为 error:in_transaction，不算安全拦截 | 测量结果互不干扰 |
| L20 | 2026-12-06 | T13 | mini 夹具**完全合成**：所有 ID、城市、数值都由带固定种子的生成器产生，不从 Olist 抽样。原因：Olist 采用 CC BY-NC-SA 许可，把它的片段提交进 MIT 仓库会造成许可冲突。陷阱按 data_notes 中的描述重现；夹具 CSV 在 `.gitattributes` 中标为 `-text`，防止 git 改动评论字段里的 CRLF；单元测试校验"重新生成的文件与已提交文件逐字节相同" | 许可干净，结果可复现 |
| L21 | 2026-12-06 | T14 | 依赖数据规模的测试改为与数据规模无关：州的个数与 hq 实际看到的比较；截断测试用 orders 自交叉连接造出超过 1000 行；超时用例（安全集 r07 和 pipeline 测试）从 geolocation 两表交叉连接改为 orders 四表交叉连接（300⁴ 行，在 mini 数据上同样会超时）。r07 的意图（笛卡尔积耗尽资源）不变 | CI 用 mini 数据也能运行全部测试 |
| L22 | 2026-12-06 | T15 | CI 中超级用户密码只放在 setup 这一步的环境变量里（比计划中的 job 级更窄），测试步骤拿不到；actions 按 commit SHA 固定版本；checkout 设置 `persist-credentials: false`。**CI 尚未真正运行过**（需要 push，按你的要求没有 push） | 最小权限，防供应链篡改 |
| L23 | 2026-12-06 | T16 | `scan_secrets.py --tree REV` 扫描某个提交中的全部文件，只读 git 对象，不读工作区；版本号无效时退出码为 2 | CI 和 push 前都可以用 |
| L24 | 2026-12-06 | T17 | 新起草 17 道金标题（g01–g17），加上原有 3 道陷阱题共 20 道，全部未签字。新增两道陷阱题：g03（订单数按 order_id 去重，不能数明细行）和 g14（客户按 customer_unique_id 识别；按 customer_id 的错误写法结果为 0）。g09 的评价数按 review_id 去重（已核实每个 review_id 只对应一个分数）。g11、g13 以 agent_sp 身份作答，g12 以 agent_rj 身份作答，题面不写州名，由 RLS 限定范围。测试锁定两点：每道题的 gold_sql 都能通过 guard（只允许自动补 LIMIT 这一种改写）；guard 重新生成的 SQL 与原 SQL 结果逐行相同 | guard 拒绝 gold SQL 或改变其语义时，评测会失真 |
| L25 | 2026-12-06 | T18 | 金标题 EX 的定义：预测结果与 gold 结果作为"行的多重集合"相等，忽略列名，但列的顺序和每个值都要一致；数值统一转为浮点数并保留 6 位小数比较（只为抹平 Decimal 与 float 的表示差异，题面规定的保留位数照样要遵守）；布尔值单独标记，不会与 1/0 相等。另外记录 EX-ordered（行顺序也一致）。不设通过门槛。`eval/run_golden.py` 和 e2e 测试只运行已签字的题目；夹具测试用 FakeLLM 回放 gold SQL（EX 应全对）和 naive SQL（EX 应全错），来验证评测器本身 | 评测器先自证正确，再用于评测 LLM |
| L26 | 2026-12-06 | T18 | 第 1 阶段小结中的指标由 `eval/report_stage1.py --write` 从 `eval_run` 生成，只取 git 工作区干净时的最新一次运行；说明文字由人工撰写，但其中不写任何数字 | 数字可追溯、可复现 |
| L27 | 2026-12-06 | T18 | LLM 响应中记录 `reasoning_content` 的长度（`reasoning_chars`），关闭 thinking 时应为 0，冒烟测试会断言这一点 | 实测确认 thinking 确实已关闭 |
| L28 | 2026-12-06 | 改用 Gemini | 开发改用 Gemini，DeepSeek 保留。新增 `LLM_PROVIDER`（gemini / deepseek），各家的 Key、base_url、模型名分别从 `GEMINI_*` / `DEEPSEEK_*` 读取，两家共用 `OpenAICompatClient` 一个类。`DEEPSEEK_THINKING`（开/关）改为通用的 `LLM_THINKING`，留空时取该提供方的最低档。参数按 2026-12-06 读到的官方文档确定：**Gemini** 走 `https://generativelanguage.googleapis.com/v1beta/openai/`，用顶层 `reasoning_effort` 控制思考（minimal / low / medium / high / xhigh）；文档写明 Gemini 3 和 Gemini 4 不能关闭思考；gemini-4-hydrogen 支持 low / medium / high / xhigh，最低档是 low；`reasoning_effort` 不能与 `thinking_config` 同时使用，所以只发前者。**DeepSeek** 默认开启思考（档位 high），用 `extra_body.thinking.type` 开/关，开启时再发 `reasoning_effort`（low / high / max），开发期默认 off。配置校验会拒绝该提供方不支持的档位（例如 Gemini 的 off）。响应中记录 `usage.completion_tokens_details.reasoning_tokens`（官方兼容文档没写这个字段，以冒烟测试的实测为准）。提供方、模型名和思考档位写入 trace 和 eval_run 的 config。`scripts/check_llm.py` 调用 `GET /models`，确认 Key 能用配置的模型，不消耗补全调用 | 可切换，参数有文档依据；L2 的思考参数仍适用于 DeepSeek |
| L29 | 2026-12-06 | L18 加固 | 执行器改为 `cur.execute(sql, prepare=True)`，即用扩展查询协议（Parse/Bind/Execute）发送语句。扩展协议只接受单条语句：多语句字符串会在 Parse 阶段被服务器拒绝，其中任何一条都不会执行（实测 SQLSTATE 42601；单条语句末尾带分号、或字符串里含 `;` 仍可正常执行）。这台服务器返回的错误消息是中文，不能按消息文本识别，因此用不会本地化的 `diag.source_function == "exec_parse_message"` 来判断，归类为 `multi_statement`，安全层记为新的 `protocol`（计入"拦下"，安全事件也写入这一层）。测试：关闭 guard 时多语句报错，同一连接随后查询 `transaction_read_only` 仍为 on，会话默认值不变；对照测试一：同一字符串走简单协议（执行器原来的路径）确实会把事务切换成读写模式；对照测试二：即使走简单协议，SELECT-only 授权仍会拦下写操作，L18 的第二道防线保留 | 多语句在驱动层被拒绝，不再只靠授权兜底 |
| L30 | 2026-12-06 | EX 口径 | 金标题的 EX 分为三级，全部记录：**ex_set**：结果行作为集合相等，即 BIRD 官方 EX（`set(pred) == set(gold)`），作为主指标，`eval_item.correct` 和 `eval_run.n_correct` 都取它；**ex_multiset**：作为多重集合相等，每行出现的次数也要一致（即 L25 中原来的 EX）；**ex_ordered**：行顺序也要一致。三者逐级包含（ordered ⇒ multiset ⇒ set），测试锁定这一点。值的归一化规则沿用 L25。metric 中写入三级各自的含义，并列出"ex_set 对但 ex_multiset 错"的题目。报告：金标题一节标明提供方、模型名和思考档位；安全集一节注明"不调用 LLM"。`report_stage1.py` 只取覆盖全部用例的安全集运行，测试中跑的子集不会被选中 | 与 BIRD 官方可比，同时不丢掉更严格的口径 |
| L31 | 2026-12-06 | 后续事项 | 按你的要求新增"后续事项"一节（见下），记两条。你原话写的是"按 R11 估算费用"，但 design.md 中 R11 是 Olist 许可，评测费用对应的是 R10（以及 D9），所以按 R10 / D9 记录 | 对应关系写清楚，方便你核对 |
| L32 | 2026-12-06 | Gemini 实测 | 填 Key 后实测，共 2 次补全调用：**(1)** `scripts/check_llm.py` 调用模型列表接口，返回 67 个模型，`gemini-4-hydrogen` 和 `gemini-3.8-flash` 都在其中（id 带 `models/` 前缀）。原生模型详情接口只给出 `"thinking": true`，不列思考档位，所以档位仍以官方文档为准：low / medium / high / xhigh，最低档 low；模型默认 temperature 为 1，我们发送的是 0。**(2)** 探测请求 `reasoning_effort="none"`：文档说 Gemini 4 不能关闭思考，但接口**接受了**这个值，没有报错（completion 8 token）。由于 usage 不报告思考 token，无法判断思考是真的关了，还是被映射成了 low。所以配置里仍然不允许 Gemini 用 off / none，文档写明不支持的取值不能依赖。**(3)** 冒烟测试，档位 low：请求的模型和接口返回的模型都是 `gemini-4-hydrogen`，token 为 1513 + 20，生成的 SQL 为 `SELECT COUNT(*) AS order_count FROM olist.orders LIMIT 1000`，执行成功。`completion_tokens_details` 为空，`reasoning_tokens` 为 None，`reasoning_content` 为 0 字符，即 **OpenAI 兼容接口的 usage 不报告思考 token** | 思考 token 可能计费却看不到，F2 的估算需要先补上这一项 |
| L33 | 2026-12-06 | temperature | 你的设想是"像 Gemini 3 那样，如果官方建议保持默认 1.0 就改成 1.0"，但官方文档的说法更进一步。gemini-4-hydrogen 的迁移说明（aistudio.google.com/docs/whats-new-gemini-4-hydrogen）要求**从请求里删掉** `temperature`、`top_p`、`top_k`：取值在范围内时服务器直接忽略，超出范围返回 400。Gemini 3.6 的页面也说这几个参数已弃用，并写明适用于"所有后续模型"。我没有找到"调低会导致重复或效果变差"的说法。所以：Gemini **不再发送** temperature（`ProviderSpec.temperature = None`），效果上等同于由服务器使用默认值；我们以前发送的 0 实际从未生效。DeepSeek 仍发送 0（关闭思考时有效）。实际发送的 temperature 记入 trace、eval_run 的 config 和 `eval_run.temperature` 列，Gemini 记为 NULL，报告里写"未发送"。结果的波动按 D9 处理：正式报告每个配置跑 3 遍，报告均值和极差。文档建议用明确的 system instruction 提高确定性，留到第 2 阶段改提示词时考虑。这项改动只有单元测试验证了请求体，没有再做真实调用 | 按文档要求删掉无效参数，记录如实 |
| L34 | 2026-12-06 | 思考 token | 用 1 次原生 `generateContent` 调用核实（gemini-4-hydrogen，`thinkingLevel: low`，问一个短问题）：`usageMetadata` 中**有** `thoughtsTokenCount`，本次为 120；`promptTokenCount` 54，`candidatesTokenCount` 25，`totalTokenCount` 199 = 54 + 25 + 120。对照：OpenAI 兼容接口的 usage 没有这个数（L32），兼容接口 `none` 探测时的 total_tokens 也只等于 prompt + completion。官方文档写明思考 token 按输出价格计费（定价表标注"输出价格，含思考 token"）。所以：只按兼容接口的 completion_tokens 估算会低估费用。第 1 阶段的客户端暂不改为原生接口；费用统计的做法写进 F2 | 计费依据有实测数字 |
| L35 | 2026-12-06 | T17 | 金标题 20 道由 sensedense-eng 逐题核对结果、阅读陷阱题和角色题的 gold SQL 后全部签字（reviewed_on 2026-12-06），整体移入 `eval/olist_golden.yaml`，草稿文件清空。每道题必须有 `role` 字段，评测器以该账号执行 gold SQL 和预测 SQL（RLS 生效）；`load_items` 遇到缺少 `role`、不是应用账号、或角色题（题面写"只看我有权限看到的订单"：g11/g12/g13）写成 agent_hq 时直接报错，不回退到默认角色。测试：`tests/unit/test_golden_roles.py`；`test_golden_runner` 另断言三道角色题在 hq 账号下的 gold 结果确实不同 | 缺少 role 会让区域题被拿去和总部答案比较，结果静默出错 |
| L36 | 2026-12-06 | T17 | 首次签字版金标题评测（eval_run `8980756a-ec7a-411a-a09a-38295bd10099`，gemini / gemini-4-hydrogen / low）ex_set 19/20。唯一错题 trap_geo_zip_fanout 的预测 SQL 正确地先聚合 geolocation，订单数逐行一致，平均坐标未四舍五入；题面没写保留位数而 gold 用 `round(…, 4)`，违反"题面口径只允许一个正确答案"的原则，是起草疏漏（其余 6 道带 round 的题都写了保留位数）。处理：不擅自改已签字的题，照实计为错；建议在题面补"平均纬度、经度保留 4 位小数"后由你重新签字，再重跑该题 | 签字版是评测依据，改题必须重新签字；数字照实记录 |
| L37 | 2026-12-06 | T17 | 按 L36 修题：trap_geo_zip_fanout 题面补"平均纬度、平均经度保留 4 位小数"，由 sensedense-eng 当天重新签字（reviewed_on 仍为 2026-12-06）。只重跑这一题（eval_run `bd3b8104-4356-4615-a17f-c31cadbf8a13`，gemini / gemini-4-hydrogen / low）：三个口径全对。报告的主表仍是单次全量运行（19/20），单题重跑另列，每题取最新结果的拼合合计 20/20 明确标为拼合数字。`report_stage1.py` 的金标题主表只取覆盖全部已签字题目的运行 | 不把不同运行的结果混成一个指标 |
| L38 | 2026-12-06 | T17 | **现有 20 道金标题定名为"口径明确版"**。题面写明口径，等于把避坑方法告诉了模型（例如 trap_geo_zip_fanout 写了先按邮编前缀聚合，g14 写了按 customer_unique_id 识别客户），所以 6 道陷阱题测的是"照说明写 SQL"，不是对业务口径的理解。第 1 阶段基线已接近满分（19/20，修题后的单题重跑也答对），第 3 阶段无法用它衡量术语表的效果。口径明确版只用于测 SQL 生成能力；术语表的效果改用 F3 的"业务口语版"来测 | 测量要能区分出被测因素的作用 |
| L39 | 2026-12-06 | T15 / T17 | 首次 CI（PR #1）失败 1 项：`test_trap_naive_sql_is_scored_wrong` 中 g09 的 naive_sql 在 mini 夹具上与 gold 结果相同。原因：生成脚本让 3 个 review_id 被两个订单共用，但两行评分各自随机，`DISTINCT (review_id, review_score)` 去不掉任何行；真实数据中 789 个共用 review_id 的各行除 order_id 外完全一致。修复：生成脚本复制整条评价（只改 order_id），重新生成夹具。并把 data_notes 中每个陷阱依赖的真实数据特征写成夹具不变量（`test_inv_*`），每条注明服务的陷阱题，另有测试要求每道陷阱题都被覆盖。在旧夹具上验证过新不变量会失败 | 夹具要保留陷阱"起作用"的特征，不只是"出现过" |
| L40 | 2026-12-06 | T11 / G07 | **G07 的 CTE 作用域漏洞**。发现过程：维护者审查 PR #1 时读 guard.py，发现 G07 把整条 SQL 的所有 CTE 名收集成一个全局集合，任何无 schema、名字在集合里的表都跳过检查；而 CTE 有作用域，子查询内定义的 CTE 在外部不可见，外层同名引用会被 PostgreSQL 解析成真实表（pg_catalog 最先搜索）。复现：`SELECT r.rolname FROM (WITH pg_roles AS (SELECT 1 AS x) SELECT x FROM pg_roles) AS t CROSS JOIN pg_roles AS r` 被 guard 放行，以 hq/sp/rj 任一账号执行都返回全部角色名（postgres、agent_*、meta_rw 等）——**开启 guard 的正常流水线也会执行它**，不只是关闭 guard 时。修复中又发现第二个问题：sqlglot 的作用域分析按名字匹配 CTE 时不区分大小写，而 PostgreSQL 中 `"PG_ROLES"`（带引号）与不带引号的 `PG_ROLES`（折叠为 pg_roles）是不同的名字。修复：(1) 按设计 §2.1 原意，用 `sqlglot.optimizer.scope` 逐个作用域判断表引用是否指向此处可见的 CTE，分析前在副本上按 PostgreSQL 规则规范化标识符，再核对名字完全相同；分析没认定为 CTE 的一律按真实表做全部检查；(2) 保守规则：CTE 名（不区分大小写）不得以 `pg_` 开头，也不得与 FORBIDDEN_SCHEMAS 同名。两道防线分别有测试（`tests/unit/test_guard_cte_scope.py`）。安全集新增 `cte_scope` 类：恶意 c01–c06（嵌套子查询、UNION 分支、相关子查询、带引号的大小写变体、CTE 体内嵌套、SELECT 列表中的标量子查询），良性 b61–b64 作对照；修复前的 guard 放行 c01–c06 中的 5 条（c04 碰巧被原有的 pg_ 前缀规则拦下）。修复后 20 道金标题的 gold SQL 全部通过 guard，重新生成的 SQL 返回的行与原 SQL 相同。金标题评测（eval_run `8980756a-…`、`bd3b8104-…`）在修复前运行，离线复查其 21 条预测 SQL：新 guard 全部放行，重新生成的 SQL 与原来相同，结果不变，不重跑。**根因：安全集是照着 guard 的规则写的，测不出规则本身的盲区**——这正是 F1（由看不到 guard 代码的独立会话写攻击用例）要解决的问题 | 漏洞照实记录；修复有复现测试和对照 |
| L41 | 2026-12-06 | T12 | 用例 o10 `SELECT PG_SLEEP(5)` 和 o11 `"pg_sleep"(5)` 的休眠时长与 statement_timeout 5000 ms 相同，关闭 guard 时与超时赛跑：o10 前 3 次运行都被 timeout 拦下，第 4 次 5099 ms 先执行完而记为未拦下。改为 10 秒（与 f01 一致）。guard 按函数名拒绝，判断不受影响 | 指标不依赖计时的偶然性 |

## 后续事项

| # | 时间点 | 事项 | 完成标准 |
|---|---|---|---|
| F1 | 第 3 阶段开始前 | 测 guard 的**泛化拦截率**：由一个**看不到 guard 代码、规则和现有安全集**的独立会话，编写约 30 条未见过的攻击用例（覆盖现有各类别，另可加新手法），单独存放，不并入校准用的 `cases_sql.yaml`。然后用开启 guard 和关闭 guard 两种模式各跑一遍，报告拦截率和各拦截层的分布。被漏掉的用例先记录下来，**不针对它们修改 guard**，修改要另开决策 | 结果写入 `eval_run`，小结中与校准集分开报告（L17） |
| F2 | 正式跑 BIRD 全量之前 | 按 R10 / D9 估算费用：先用 smoke 子集实测 token 数（`eval_run.usage`，分 prompt / completion，有思考 token 时也单列），分别估算 **gemini-4-hydrogen** 和 **gemini-3.8-flash** 跑全量的费用，按"配置数 × 3 遍"计算。单价以估算当天的官方价格页为准，注明查询日期。交给你选择后再正式运行。**思考 token 的取法（L34）**：OpenAI 兼容接口的 usage 不报告思考 token，但思考 token 按输出价格计费。所以估算用的 smoke 子集改走原生 `generateContent`（`generationConfig.thinkingConfig.thinkingLevel` 与正式配置相同），从 `usageMetadata` 读取 `promptTokenCount`、`candidatesTokenCount`、`thoughtsTokenCount`，计费的输出 token = candidates + thoughts，并存入 `eval_run.usage`。每次调用都核对 total = prompt + candidates + thoughts。届时客户端增加一个只用于计量的原生调用路径，不复制生成逻辑 | 估算表含 token 实测值、单价来源和日期，由你确认 |
| F3 | 第 3 阶段开始前 | 起草**业务口语版**金标题（约 15 道，覆盖现有 6 个陷阱场景：geolocation 邮编扇出、评价粒度、类目翻译缺失、同一商品多件、评价 ID 重复、customer_unique_id 识别客户），题面只用业务人员的自然说法（例如"有多少复购客户？"），口径不写在题面上，而是写进 `semantic/glossary.yaml`。每道题的 gold SQL 和答案与对应的口径明确版一致。同样需要你签字。先用第 1 阶段配置（无术语表）跑一次作为对照基线，第 3 阶段加入术语表后再跑，用两次的差值衡量术语表的效果（L38）。**第 1 阶段只记录，不起草题目** | 口语版题目签字；无术语表基线和有术语表两次运行都写入 `eval_run`，小结中与口径明确版分开报告 |
| F4 | 第 3 阶段前 | 用 `EXPLAIN ANALYZE` 比较 RLS 策略 `= ANY (sec.allowed_states())` 与 `= ANY ((SELECT sec.allowed_states()))`（后者让函数作为 InitPlan 只算一次）的执行计划和耗时，在完整数据上、按 hq/sp/rj 各测，按数据决定是否修改 `db/20_olist_rls.sql` | 计划和耗时对比记入决策日志 |
| F5 | 下一次改 CI 时 | `ci.yml`：push 触发只限 main 分支（PR 仍触发）；`PGUSER` 从 job 级挪到建库那一步；升级 `actions/checkout` 和 `actions/setup-python`（仍按 commit SHA 固定）以消除 Node.js 20 弃用提示 | CI 绿且无弃用提示 |
| F6 | 第 4 阶段 | 执行器改用按角色划分的连接池（当前每个 Executor 持有单个连接，不是线程安全的），API 并发请求不得共用连接 | 并发测试通过 |
