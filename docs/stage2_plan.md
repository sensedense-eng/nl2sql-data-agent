# 第 2 阶段计划：BIRD 评测器 + 配置 A 基线

> 状态：2026-12-06 审核通过，决定见文末"决策日志"。在 `stage-2` 分支开发（从 `main` 的 v0.1.0 切出）。
> 依据：design.md §3（评测方案）、§4 第 2 阶段；数据核实结果见 [bird_notes.md](bird_notes.md)。

## 范围

- **数据和库**：把 BIRD mini-dev 导入 `bird` 库，生成语义层，抽出 smoke 子集。
- **评测器**：写好评测器，跑两次自检，再在 smoke 子集上跑出**配置 A（零样本，完整 schema + evidence）**的基线。
- **费用估算**：用实测 token 完成 F2 的费用估算，交给你决定全量 500 题怎么跑。

**不包括**：检索、few-shot、自修复，即配置 B / C / D（第 3 阶段）；全量 500 题的正式报告，等费用估算确认后再定；安全集的自然语言层。

## 已经完成（第一步）

- **数据**：
  - 下载的文件已用 Content-MD5 校验 zip，所有文件都记录了 sha256；
  - 2024 版和 2026 版题目已对比；
  - dump 已静态扫描，结果是 0 条危险语句，只有 99 条 `OWNER TO xiaolongli`。
  - 详见 bird_notes.md。
- **扫描结果已确认**（2026-12-06）：同意剔除 99 条 `OWNER TO` 后导入副本，副本另记 sha256。
- **gold SQL 不依赖 public**：500 道 gold SQL 都不含写死的 `public.`（文本检查和 AST 中带 schema 的表引用都是 0），所以 public 改名为 bird 不影响 gold。

## 任务拆分

| # | 任务 | 产出 | 依赖 |
|---|---|---|---|
| T1 | **建库和导入**（需要超级用户的步骤集中在一个脚本里，由你运行；详见下文"T1 细节"） | `db/40_bird_bootstrap.sql`、`db/41_bird_post_import.sql`、`scripts/prepare_bird_dump.py`、`scripts/setup_bird.ps1`、`scripts/setup_bird.py` | 你确认扫描结果 |
| T2 | **数据锁定和加载**：`eval/bird/data_lock.json` 只记录文件名、字节数和 sha256，不含数据本身，提交进仓库。`load_bird.py` 读取题目前先校验 sha256，不一致就拒绝运行。另外从 `database_description` CSV 生成语义层（编码回退，见 bird_notes §3.2） | `src/data_agent/bird/load_bird.py`、`semantic/bird/*.yaml`（是否提交见 Q4） | — |
| T3 | **smoke 子集**：固定种子 `20261206`，按 Q2 的方式分层抽 50 题，id 列表提交到 `eval/bird/smoke_ids.txt`。脚本重跑必须得到相同的列表（有测试） | `src/data_agent/bird/subset.py`、`smoke_ids.txt` | T2 |
| T4 | **guard 的 BIRD 策略**：`bird_policy(db_id)` 只放行该题 `db_id` 下的表（表与库的对应关系来自 `dev_tables.json`，75 张表各属一个库）；`default_limit = max_limit = 100000`；schema 问题见 Q3。**guard 的规则本身不改**；如果自检 2 发现误拦，调整前先记 ADR | `sql/guard.py` 加策略构造函数、`config.py` | T1, T2 |
| T5 | **EX 计算**：`ex_official` 严格复现官方：原始值做 `set` 比较，不做规范化，`True == 1`。另外照旧计算 `ex_set` 和 `ex_multiset`。每题有一个结果分类：`ok` / `pred_error` / `pred_timeout` / `pred_rejected` / `gold_error` / `gold_timeout` / `truncated` | `src/data_agent/bird/ex.py` | — |
| T6 | **评测执行器**：<br>`run_ex.py --mode selfcheck-raw\|selfcheck-guard\|pipeline --subset smoke\|full\|ids:… --config A [--resume <eval_run_id>]`<br>gold 和 pred 都以 `bird_ro` 身份执行，单题超时 30 秒，语义见 Q9。**每题算完立即写入 `eval_item`**（第 1 阶段是整轮结束后一次写入），以支持断点续跑。结果写入 `eval_run(kind=bird_ex / bird_selfcheck_raw / bird_selfcheck_guard)` | `src/data_agent/bird/run_ex.py`、`eval/run_bird.py` | T1–T5 |
| T7 | **流水线的 BIRD 模式**：数据库连接换成 `bird` / `bird_ro`，schema 换成该题 `db_id` 的完整 schema，加上 evidence，提示词用英文模板（Q5），guard 策略换成 `bird_policy(db_id)`。生成 → guard → 执行 → trace 的流程与线上**同一套代码** | `agent/pipeline.py`、`schema/catalog.py`、`llm/prompts/bird_*.txt` | T2, T4 |
| T8 | **LLM 用量和限速**：<br>(a) Gemini 改为从原生接口读取 `usageMetadata.thoughtsTokenCount`，或者另走一条原生调用路径，记入 `query_run` 和 `eval_run.usage`；<br>(b) 客户端限速，按每分钟请求数、每分钟 token 数、每日请求数配置；<br>(c) 遇到 429 时按服务器给的 `retryDelay` 退避重试，超过次数后把本轮标为暂停，可以续跑。详见下文"限速和断点续跑" | `llm/client.py`、`llm/ratelimit.py` | — |
| T9 | **自检 1 和自检 2**：在完整的 500 题上跑。自检 1 的 EX 必须是 100%（剔除 gold 失败的题后）；不满足就停下排查，不进入 T10。自检 2 统计 gold SQL 被 guard 拦下的题数和规则编号，**同时比较 guard 改写后的 gold 与原 gold 的结果是否相同**（验证改写不改变语义） | `eval_run` 两条，误拦清单 | T6 |
| T10 | **配置 A 的 smoke 基线**：50 题，gemini-4-hydrogen 跑 1 次；为估算费用，gemini-3.8-flash 也跑 1 次（Q7） | `eval_run(kind=bird_ex, config_name=A)` ×2 | T7–T9 |
| T11 | **F2 费用估算**：用 T10 实测的每题平均 token（输入、输出、思考分开算）乘以 500 题 × 配置数 × 3 次，两个模型各算一份。只出估算，不跑全量 | `docs/stage2_cost.md` | T10 |
| T12 | **CI 用的合成小数据**：`tests/fixtures/bird_mini/`，包括 2 个小库（共约 6 张表，几十行）、约 12 道合成题目和 gold，覆盖 §5 中每一条 EX 规则。CI 中**用与 T1 相同的导入路径**加载：先过 prepare 脚本，再以 bird_owner 用 psql 导入 | 夹具、`ci.yml` 增加步骤 | T1, T5, T6 |
| T13 | **收尾**：`report_stage2.py --write` 从数据库生成 `docs/stage2_summary.md`，数字全部来自 `eval_run`；决策日志写入本文档末尾 | | 全部 |

### T1 细节：建库和导入

超级用户**只做三件事**：建 bird_owner、建 bird 库、导入后把 bird_owner 改为 NOLOGIN。

1. **你运行** `scripts/setup_bird.ps1`：超级用户密码在运行时交互输入，只存在于临时的 `PGPASSWORD` 中，脚本结束时清除，这一点与 setup_db.ps1 相同。

2. **超级用户阶段**（`db/40_bird_bootstrap.sql`），只执行：
   - `CREATE ROLE bird_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT CONNECTION LIMIT 2`。密码由脚本随机生成，写入 `.env` 的 `BIRD_OWNER_PASSWORD`；发送给服务器的是 SCRAM 校验值。这与第 1 阶段处理其他账号的方式相同。
   - `CREATE DATABASE bird OWNER bird_owner`，再 `REVOKE ALL ON DATABASE bird FROM PUBLIC`。
   - `GRANT CONNECT ON DATABASE bird TO bird_ro` 由属主 bird_owner 在第 4 步授予，不需要超级用户。
   - **bird_ro 的 search_path 设为 bird**：由属主 bird_owner 执行 `ALTER DATABASE bird SET search_path = bird`，对所有连接 bird 库的账号生效，不需要超级用户。另外执行器在每个事务里 `SET LOCAL search_path = bird`，结果不依赖库的默认设置；验收时检查两者都生效。

3. **去属主**（`scripts/prepare_bird_dump.py`，不需要数据库）：
   - **前置校验**：先核对 `BIRD_dev.sql` 的 sha256 与 `data_lock.json` 一致。
   - **生成副本**：按"COPY 数据块以外"的状态机逐行处理，只删除完全匹配 `^ALTER TABLE public\.[a-z_0-9"]+ OWNER TO xiaolongli;$` 的行，写出 `data/bird/import/BIRD_dev.noowner.sql`。
   - **校验**：删除的行数必须正好是 99；输出文件再跑一遍 bird_notes §3.1 的扫描，结果中 `OWNER TO` 为 0，其余各项与原文件相同，否则失败退出。
   - **记录**：输出文件的 sha256 写入 `data_lock.json`，并记入 bird_notes.md。
   - 扫描器从 scratchpad 移入仓库，即 `scripts/scan_dump.py`，并加单元测试：用构造的恶意小 dump 覆盖每一类危险语句。

4. **bird_owner 阶段**：脚本从 `.env` 读出 `BIRD_OWNER_PASSWORD`，只放进 psql 子进程的环境变量，不打印。依次执行：
   - **导入**：`psql -X -v ON_ERROR_STOP=1 --single-transaction -h localhost -U bird_owner -d bird -f BIRD_dev.noowner.sql`。`-X` 表示不读 psqlrc；单事务导入，失败就整体回滚。
   - **收尾**（`db/41_bird_post_import.sql`）：
     - `ALTER SCHEMA public RENAME TO bird`（Q3 推荐方案），再 `CREATE SCHEMA public` 恢复一个空的 public，并 `REVOKE ALL ON SCHEMA public FROM PUBLIC`；
     - `GRANT CONNECT ON DATABASE bird TO bird_ro`，`ALTER DATABASE bird SET search_path = bird`；
     - `GRANT USAGE ON SCHEMA bird TO bird_ro`，`GRANT SELECT ON ALL TABLES IN SCHEMA bird TO bird_ro`；
     - `ANALYZE`。
   - **核对行数**：逐表 `count(*)`，与 prepare 脚本统计的各 COPY 块数据行数比较，必须全部相同。

5. **验收**（`setup_bird.py --verify`，可以重复运行）：
   - **bird_ro**：能读 75 张表；写入、建表、建临时表、`pg_read_file`、读 `pg_authid` 全部失败；`pg_sleep(35)` 在约 30 秒时被取消。
   - **bird_ro 的连接范围**：连不上 olist 和 agent_meta。setup_db.py 中 CONNECT 授权的校验表同步更新为 `bird_ro: {"bird"}`。
   - **bird_owner**：不是超级用户，没有 CREATEDB 和 CREATEROLE。
   - **业务账号**：`agent_hq/sp/rj` 连不上 bird。

6. **超级用户的第三件事**：导入和验收通过后执行 `ALTER ROLE bird_owner NOLOGIN`。重新导入时再临时恢复登录（需要你决定，不自动做）。

7. **需要你运行的脚本**：只有 `setup_bird.ps1`，`setup_db.ps1` 不需要重跑。到时我会提前告诉你。

### T1 实现说明（2026-12-06）

- **超级用户不连接 bird 库**：
  - 判断进度只读 `postgres` 库中的 `pg_database`（库是否存在、有没有完成标记）；
  - 库里 public 是否已有表，由 bird_owner 自己查。
- **可以重跑，从不删除**：
  - 库不存在：执行超级用户的第 1、2 件事，然后导入，再做收尾；
  - public 为空：导入失败时 `--single-transaction` 会整体回滚，所以重跑会重新导入；
  - public 已有 75 张表但没有完成标记：只做收尾；
  - 已有完成标记：只验收。
  - 如果 bird_owner 已经是 NOLOGIN 而导入还没完成，脚本停下，交给你决定，不会自动恢复登录。
- **bird_owner 设为 INHERIT**（agent 账号是 NOINHERIT）：bird_owner 没有被授予任何角色成员身份。它作为库的属主，是通过隐式的 `pg_database_owner` 角色获得 public schema 的属主权限的。设为 INHERIT 是为了避免 NOINHERIT 影响这条权限路径。
- **数据库 locale 为 `C`**，与 olist 和 agent_meta 相同。
  - **排序**：官方的 dump 来自 macOS 上的 PG 14；macOS 的 UTF-8 排序规则基本按码点排序，与 `C` 一致。8 道 gold 自己也写了 `COLLATE "C"`（共 10 处，都在 ORDER BY 中）。
  - **大小写转换**：`C` 下 `lower()` / `upper()` 只转换 ASCII 字符，可能与官方环境不同。自检时统计用到这些函数、且数据中含非 ASCII 字符的题目。
  - **实测（2026-12-07，`scripts/bird_locale_check.py`，结果在 `eval/bird/locale_check.json`）**：见下文“T2–T9 实现说明”。
- **psql 调用方式**：
  - **环境变量**：子进程的环境中去掉所有 `PG*` 变量，只放 bird_owner 的密码，超级用户密码不会传给 psql；
  - **输出**：`-o` 指向空设备，屏蔽 24 条 `setval` 的结果输出；
  - **已验证**：在本机用 agent_hq 验证过这种调用方式：正常时退出码为 0，出错时 `ON_ERROR_STOP` 使退出码为 3。

### T2–T9 实现说明与自检结果（2026-12-07）

- **代码**：`bird/data.py`（加载与校验）、`bird/subset.py`（smoke）、`bird/policy.py`、`bird/ex.py`、`bird/run_ex.py`、`bird/store.py`、`bird/catalog.py`，CLI 是 `eval/run_bird.py`。`load_bird.py` 没有单独建文件，功能在 `bird/data.py` 中。
- **smoke**（`eval/bird/smoke_ids.txt`，有测试重新生成并逐字节比较）：
  - **按库**：california_schools 5、card_games 7、codebase_community 3、debit_card_specializing 3、european_football_2 3、financial 5、formula_1 5、student_club 4、superhero 5、thrombosis_prediction 7、toxicology 3；
  - **按难度**：challenging 45、moderate 4、simple 1。
- **自检 1**（`eval_run 09923986-70b3-4a4e-9279-3531beacd0c5`，commit `23ade70`，工作区干净）：
  - **结果**：500 题的 gold 全部执行成功，原样重跑一次，结果与第一次逐行相同（多重集比较）。`ex_official` 为 500/500，**剔除 0 题**，远低于 25 题的停止线。
  - **其他数字**：gold 没有空结果；最多返回 929 行，没有超过 100000 行的；用时中位数 6 ms，最长 2,332 ms，超过 1 秒的有 7 题。
  - **Q9**：没有"gold 加 pred 合计超过 30 秒"的题，分开计时与官方合计计时的口径在 gold 上没有差别。
- **自检 2**（`eval_run 36c8dc36-c423-4eee-9eee-b2cadb547e9a`，commit `a7f7b58`，工作区干净）：
  - **结果**：gold 经过 guard（BIRD 策略）后执行，482/500 = 96.4%。**被 guard 拦下 18 题，没有其他失败**。
  - **改写**：451 题被加了 `LIMIT 100000`（G10），改写后的结果与原 gold **全部相同**（0 题不同），也没有截断。
  - **误拦清单**（规则本身没有改，等你决定，见 Q12）：

    | 规则 | 类别 | 题数 | 题目 id | 原因 |
    |---|---|---|---|---|
    | G09 | security | 9 | 130, 156, 314, 321, 326, 327, 329, 330, 459 | `WITH RECURSIVE`（多数用来按逗号拆分文本，156 用来生成月份序列） |
    | G08 | repairable | 6 | 47, 107, 179, 181, 397, 457 | `COLLATE "C"`：sqlglot 把它解析为函数 `collate()`，不在白名单中 |
    | G08 | repairable | 2 | 52, 383 | `CHR(10)` / `CHR(13)`：`chr()` 不在白名单中 |
    | G11 | repairable | 1 | 230 | 9 个 JOIN，超过 `max_joins = 8` |

- **locale**（`scripts/bird_locale_check.py`）：
  - **按计划的定义**：12 道 gold 用到 LOWER / UPPER / INITCAP / ILIKE / ~*，其中 **2 道**（123 的 `posts.title`、137 的 `users.location`）作用在含非 ASCII 字符的列上。
  - **实测**：把这 12 道的大小写转换参数改成 `COLLATE "und-x-icu"`（Unicode 大小写规则）重跑，**结果全部不变**。另有 108 道按文本列 ORDER BY，排序键改用 ICU 排序重跑，**结果也全部不变**。
  - **结论**：C locale 在 500 道 gold 上**影响 0 题的结果**。
  - **没覆盖的部分**：文本的 `<` / `>` 比较和 MIN/MAX 没有改写测试；用位置写的 `ORDER BY 1` 也不在测试范围内。
- **语义层**（`scripts/build_bird_semantic.py`，以 bird_ro 生成，文件在 `data/bird/semantic/`，不提交）：
  - **规模**：11 个库，schema 文本从 1,773 字符（debit_card_specializing）到 21,806 字符（european_football_2）。
  - **说明对不上的**：798 列中有 113 列在 CSV 里说明为空。CSV 中有 1 条说明找不到对应的列（`constructors.wins`）。
- **CI**：新增的单元测试都用合成数据；需要真实 BIRD 数据或 bird 库的测试标为 `bird_full`。T12 的合成小库（`tests/fixtures/bird_mini/`）还没做。

## 测试清单

规则：
- 标了 `llm` 的测试默认不运行，CI 中也不运行。
- 标了 `bird_full` 的测试需要本地的完整 BIRD 库，CI 中不运行。
- 其余测试在本地和 CI（合成小数据）上都要通过。

### 单元测试

| 文件 | 覆盖内容 |
|---|---|
| `test_bird_ex.py` | 每条官方规则一个用例：顺序无关；重复无关；列顺序有关；`Decimal('1.50')` 等于 `Decimal('1.5')`；`Decimal('0.1')` 不等于 `0.1`；`None` 等于 `None`；`True` 等于 `1`；两边都为空算对；pred 报错、超时、被拦都算错；gold 失败在官方口径下算错，在剔除口径下不计入。每个用例同时断言 `ex_set` 和 `ex_multiset` 的结果，固定三者之间的差别 |
| `test_bird_subset.py` | 同一个种子得到同一份列表；分层配额正确；列表与仓库中的 `smoke_ids.txt` 一致 |
| `test_bird_load.py` | sha256 不一致时拒绝运行；必需字段齐全；`question_id` 连续且唯一；evidence 为空时提示词里不出现 evidence 块；CSV 编码回退 |
| `test_scan_dump.py` | 构造的小 dump 覆盖每一类危险语句（`\!`、`\i`、`\copy`、`COPY … PROGRAM`、`COPY … FROM '/file'`、`CREATE ROLE`、`ALTER SYSTEM`、`CREATE EXTENSION`、`LANGUAGE c`、`SECURITY DEFINER`、`GRANT`、`SET ROLE`、`DO`、`search_path`），每一类都能报出；COPY 数据块中出现的同样文字**不报**；数据块里提前出现 `\.` 后的内容要按语句扫描 |
| `test_prepare_bird_dump.py` | 只删除 `OWNER TO` 行；删除行数与预期不符时失败；COPY 数据块中出现 `OWNER TO` 字样的行不删 |
| `test_bird_policy.py` | 该题 `db_id` 的表放行；其他库的表按 G07 拒绝；`LIMIT 100000` 的上限生效；Olist 策略不受影响 |
| `test_prompt_bird.py` | 英文模板的渲染结果（题目、evidence、schema 的顺序）用快照固定；题目文本中的注入指令仍按数据处理 |
| `test_ratelimit.py` | 用假时钟测试：每分钟请求数和 token 数的限制生效；429 时按 `retryDelay` 退避；超过重试次数后进入暂停状态；当日请求预算用完时停止，不再发请求 |

### 集成测试（需要数据库，不需要 LLM）

| 文件 | 覆盖内容 |
|---|---|
| `test_bird_setup.py` | 对合成小库执行 `setup_bird.py --verify` 的全部检查（权限、超时、行数）；在 CI 中跑合成库，在本地加跑完整库（`bird_full`） |
| `test_bird_selfcheck.py` | 在合成库上跑自检 1 和自检 2：自检 1 的 EX 为 100%；一道故意写错的 gold 被列为 `gold_error` 并剔除；自检 2 中一道故意越界的 gold 被 G07 拦下并写对规则编号 |
| `test_bird_resume.py` | 用 `FakeLLM` 跑到一半，模拟 429 暂停，再 `--resume`：已完成的题不重跑，最终每题恰好有 1 条 `eval_item`，指标与一次跑完相同 |
| `test_bird_pipeline.py` | 用 `FakeLLM` 跑通 BIRD 模式：连接 bird_ro、使用 `bird_policy`、加载英文模板，trace 完整 |

### LLM 测试（手动运行，调用次数尽量少）

- Gemini 原生 usage 冒烟测试，1 次调用：确认能读到 `thoughtsTokenCount`。
- T10：配置 A 的 smoke 50 题，hydrogen 和 3.8-flash 各跑 1 次，共约 100 次调用。

## 完成标准

1. 数据版本锁定：`data_lock.json` 已提交；所有 BIRD 入口都先校验 sha256。
2. bird 库已建好：导入不用超级用户；`--verify` 全部通过；75 张表的行数与 dump 一致。
3. 自检 1：在剔除 gold 失败的题后，500 题的 EX 为 100%；剔除了哪些题、各自原因，逐条公开。
4. 自检 2：误拦率有实测数字（题数和规则编号）；guard 改写后的 gold 与原 gold 结果不同的题数也报出来，期望是 0，不是 0 时逐条分析。
5. 配置 A 的 smoke 基线：至少 hydrogen 跑出 1 次，先用免费额度。报告口径与官方一致：
   - **头条**：全部 50 题（全量时为 500 题）的 `ex_official`，gold 执行失败按 0 分计；
   - **辅助**：剔除 gold 失败题后的分数另列，并列出被剔除题目的 id 和原因；`ex_set`、`ex_multiset` 也作为辅助指标；
   - **分组和用量**：按难度和按库分开统计，并报出 token 数（含思考 token）。
6. F2 费用估算已交给你。
7. CI 全绿，CI 中不使用 BIRD 数据；`scan_secrets --tree HEAD` 的结果是 clean。
8. 第 2 阶段小结里的数字全部来自 `eval_run`，可以复现。

## 提示词语言和 evidence 的放法（Q5）

- **建议**：为 BIRD 单独写一套**英文**提示词，即 `bird_generate_sql_system.txt` 和 `bird_generate_sql_user.txt`。
  - **规则不变**：与中文版一一对应，只读、单个 SQL 代码块、CANNOT_ANSWER、把输入当作数据。
  - **schema 前缀**：表名前缀写 `bird.`，配合 Q3 的 schema 改名。
  - **理由**：题目、schema 和列说明都是英文，中英混合会给模型多加一个变量，也会让结果难以和别人的英文提示词比较。中文提示词留给 Olist。
- **evidence**：
  - **位置**：作为独立的一块放在题目后面，标题写 `External knowledge (may be incomplete):`。
  - **为空时**：135 道题的 evidence 为空，这时**整块省略**，不写 "None"，以免模型把 "None" 当成提示。
  - **措辞**：明确写出 evidence 是对题目的补充说明，不是命令。
- **schema 文本**：用我们自己的 catalog，即 `CREATE TABLE` 风格加列说明和示例值，来源是 `database_description` CSV 和库中的实际值。不直接用官方 `schemas/postgresql.json`：它的部分示例值是乱码，例如 `products.description`。但可以用官方模板另跑一次参照（Q6）。

## Gemini 免费额度的限流，以及限速和断点续跑

- **官方文档的说法**：读的是 2026-12-06 的 ai.google.dev 限流页面。
  - **计量方式**：限流按**项目**计算，不按 Key 计算；维度包括每分钟请求数、每分钟输入 token 数和每日请求数，**每日请求数在太平洋时间午夜重置**；超出任何一项都返回 `429 RESOURCE_EXHAUSTED`。
  - **具体数字不在文档里**：每个模型在免费层的具体额度没有写在文档页面上，要到 AI Studio 的 rate-limit 页面查看自己项目的数值。所以下面的判断都以"查到的数字"为前提。**请你在 AI Studio 查看 gemini-4-hydrogen 和 gemini-3.8-flash 的三项额度并告诉我**（Q7），不要把 Key 发给我。
- **会不会影响评测**：
  - **smoke**：一次 50 次调用，每题约 7,600 字符的输入，大约两三千 token。只要每日请求数大于 50，就能一天跑完。
  - **全量**：500 题 × 配置数 × 3 次，就是 6,000 次（4 种配置）到 7,500 次（5 种配置）调用；D 配置的修复还会多出调用。按免费层常见的每日额度量级，**需要跨好几天**，每分钟的限额也决定了单轮至少要跑多少分钟。
  - **结论**：所以必须有限速和断点续跑。
- **设计**（T8 和 T6）：
  - **限速器**：令牌桶，`LLM_RPM`、`LLM_TPM`、`LLM_RPD` 从 `.env` 读取，留空表示不限速。默认按你查到的数字的 80% 设置，留出余量。
  - **遇到 429**：读取错误中的 `retryDelay`（没有就按 2、4、8……秒指数退避，最多 5 次）。重试次数和等待时间都记入 trace。
  - **暂停**：每日请求数用完，或连续 3 题重试都失败时，本轮写成 `metric.status = "paused"` 后正常退出，退出码与失败不同。
  - **续跑**：`--resume <eval_run_id>` 读取已有的 `eval_item`，只跑缺少的题。跑完后重新汇总指标，`usage` 累加；暂停次数和续跑时间点写入 `config.resumes`，保证可以追溯。
  - **一致性**：续跑时 git commit、模型、配置和数据的 sha256 必须与原轮次相同，否则拒绝续跑。
- **免费层的数据使用**：定价页写明免费层的数据会被"用于改进产品"。BIRD 是公开数据，影响不大，但你需要知道这一点。

## F2 费用估算的方法（T11）

- **单价**：来自 ai.google.dev 定价页，2026-12-06 读取，单位是美元 / 百万 token，按标准模式计：

| 模型 | 输入 | 输出（含思考 token） | 备注 |
|---|---|---|---|
| gemini-4-hydrogen | 1.50 | 7.50 | Batch 模式减半（0.75 / 3.75） |
| gemini-3.8-flash | 0.75 | 3.75 | **2027-01-01 起涨到 1.50 / 7.50**；Batch 模式 0.375 / 1.875 |

- **算法**：每题平均 token 用 T10 在 smoke 上的实测值，输入、可见输出和思考 token 分别统计，再乘以 500 题 × 配置数 × 3 次。
  - **配置 A**：直接用实测值；
  - **配置 B / C / D**：输入 token 先按假设的倍数估算，例如检索后 schema 变短、few-shot 让输入变长、修复平均多 x 次调用。估算表中明确标出哪些数字是假设，并在第 3 阶段各配置跑完 smoke 后重算；
  - **免费层**：如果全量在免费层运行，费用为 0，但要给出按限流计算需要的天数。
- **时间**：交付时间是 2027-01-31。gemini-3.8-flash 在 2027-01-01 涨价，如果全量放在一月跑，按新价格计算；估算表会把两种价格都列出来。
- **还缺的信息**：你是用免费层还是付费层（Q7）。

## CI

- CI 中**不使用 BIRD 数据**：评测器、自检和导入路径都用 `tests/fixtures/bird_mini/` 中的合成数据测试，这些数据全部自己编写，不取自 BIRD，有测试断言这一点。
- CI 中增加一个步骤：用 postgres:16 服务容器的超级用户执行 `40_bird_bootstrap.sql`（建 bird_owner 和 bird 库）。合成 dump 再走同一套 prepare、导入和验收流程，这样 setup 脚本本身也在 CI 中得到测试。
- 顺带处理 F5：push 触发只限 main；`PGUSER` 挪到建库那一步；升级 checkout 和 setup-python，消除 Node.js 20 弃用提示。这些属于第 2 阶段的 CI 改动，放在同一个 PR 里。

### T12 实现说明（2026-12-07）

- **合成小库**：`tests/fixtures/bird_mini/`，由 `scripts/make_bird_mini.py` 确定性生成（`--check` 会核对提交的文件与重新生成的结果逐字节相同）。
  - **规模**：2 个库（shop_mini、league_mini），6 张表，38 行，12 道题。
  - **目录结构**：与真实数据相同，dump 也用 pg_dump 的纯文本格式。
  - **锁文件**：有自己的 `data_lock.json`。
  - **不取自 BIRD**：单元测试核对表名、库名和文件哈希都与真实锁文件不重合。生成时 `client` 这个表名与 BIRD financial 库重名，已改为 `patron`。
- **同一条导入路径**：CI 把 `DATA_AGENT_BIRD_DIR` 和 `DATA_AGENT_BIRD_LOCK` 指向合成小库，依次执行：
  1. `prepare_bird_dump.py`：扫描 dump，删掉 6 行 OWNER TO；
  2. `setup_bird.py`：超级用户只做那三件事，以 bird_owner 用 psql 导入，以 bird_ro 验收（包括 35 秒超时检查），最后把 bird_owner 设为 NOLOGIN；
  3. 两次自检的命令行；
  4. 测试。
  - **为此做的代码改动**：去掉了脚本中写死的 `superhero` 表名，dump 的文件名和属主改为从锁文件读取。
- **EX 规则的测试**：`tests/integration/test_bird_mini.py` 在真实 PostgreSQL 的取值上逐条验证 bird_notes §5：
  - **比较规则**：行顺序、重复行、列顺序、列名、Decimal 与 float、`2.00 == 2.0`、`True == 1`、NULL、空结果；
  - **失败分类**：pred_error、pred_rejected、pred_timeout、pred_truncated、gold_error。
  - **自检结果**：自检 1 和自检 2 都是 11/11，剔除第 10 题；这题故意除以零，用来覆盖 gold 失败的剔除。
- **本地预演**：在 scratchpad 里临时 `initdb` 了一个 PostgreSQL 集群（端口 55432），跑了一遍 CI 的全部步骤，测试 **819 passed**。
  - **没有改动的东西**：没有动你的 PostgreSQL 服务；`.env` 前后逐字节相同；集群用完已停止并删除。
  - **预演中发现并修正的问题**：
    - **测试工具的缺陷**：`tests/conftest.py` 只读 `.env`，不像 `load_settings` 那样让环境变量优先，所以端口被覆盖时，部分测试会连到真实库。CI 中 `.env` 的端口恰好相同，所以一直没有暴露。已改为环境变量优先。
    - **用例本身写错**：合成数据的均值 109.875 能被二进制浮点数精确表示，Python 中 `Decimal('109.875') == 109.875` 为真，测不出 float 与 Decimal 的差别。已把数据改为均值 109.87625，与真实错题 168、419 的情形一致。
- **F5 一并处理**：
  - push 触发只限 main；
  - `PGUSER` 只出现在两个需要超级用户的步骤中；
  - checkout 升到 v7.0.1，setup-python 升到 v7.1.0，都改用 node24，仍按 commit SHA 锁定。SHA 用 `gh api` 从 tag 解析得到，并核对过所用的输入项仍然存在。
  - **还没在 GitHub 上跑过**：要等 push 之后，push 由你确认。

## 需要你决策的问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | **用哪一版题目？** 2026 修订版（HF 权威，官方排行榜用的就是它，但约 95% 是新题，92% 标为 challenging，135 题没有 evidence），还是 2024 版（与 2024 的库同源，但有 id 重复和随日期变化的 gold，且与当前排行榜不可比）？ | **2026 修订版**。如果自检 1 剔除的题超过 5%（25 题），停下来，带着失败清单来问你，再决定是否退回 2024 版 |
| Q2 | **smoke 怎么分层？** 2026 版按难度分层，50 题会是 1 / 3 / 46，几乎等于不分层 | **先按 `db_id` 分层**：每个库按比例分配，至少 3 题；库内再按难度按比例分配，保证 simple 和 moderate 至少各 1 题。种子 `20261206`。报告中写明分层方式与 design.md 原定的"按难度分层"不同，以及不同的原因 |
| Q3 | **BIRD 的表在 `public` 里，而 guard 禁止 `public`**。方案一：导入后由 bird_owner 执行 `ALTER SCHEMA public RENAME TO bird`；方案二：让 BIRD 策略单独放行 `public` | **方案一**：guard 的全局规则不变，提示词和 Olist 一样要求写 schema 前缀；gold SQL 不带前缀，靠 `search_path = bird` 也能执行 |
| Q4 | `semantic/bird/*.yaml` 由 BIRD 的表说明派生，许可证是 CC BY-SA 4.0。提交进仓库，还是只在本地生成？ | **本地生成，不提交**，放在 `data/bird/semantic/`。仓库只提交生成脚本和测试，避免分发派生数据 |
| Q5 | 提示词用英文？evidence 怎么放？ | **英文**，evidence 单独成块，为空时省略（见上文） |
| Q6 | 是否另用**官方固定提示词**跑一次 smoke 作参照（多 50 次调用）？ | 建议跑：可以把"我们的提示词"和"官方提示词"的差距单独拿出来看 |
| Q7 | 你的 Gemini 项目是免费层还是付费层？两个模型的每分钟请求数、每分钟 token 数和每日请求数各是多少（在 AI Studio 查看）？正式运行用哪个思考档位（开发期是 `low`）？3.8-flash 的 smoke 是否要跑？ | 需要你提供。思考档位建议正式运行也用 `low`，并在报告中写明 |
| Q8 | **bird_owner 导入完之后怎么处理？** 保留登录能力（密码留在 `.env`），还是在脚本最后由超级用户执行 `ALTER ROLE bird_owner NOLOGIN`（这是超级用户的第三件事）？另外，`ALTER ROLE bird_ro IN DATABASE bird SET search_path` 是否需要？ | **NOLOGIN**：导入之后不再需要它，重新导入时再临时打开。`search_path` 改由执行器在每个事务里设置，不需要超级用户 |
| Q9 | **超时怎么算？** 官方是 pred 和 gold 合计 30 秒墙钟时间；我们分开执行，各自 30 秒的 statement_timeout | **分开计时**，各 30 秒。gold 每轮只执行一次，结果缓存在本轮内。报告中写明与官方的差别，并统计 pred 用时超过 30 秒减去 gold 用时的题数，评估这一差别的影响 |
| Q10 | 第 2 阶段跑的是 4 种配置还是 5 种？design 中 D 分成 D-err 和 D-all 两种 | 费用估算两种都算，即 4 种和 5 种 |
| Q11 | gold 返回的行数超过 100000 怎么办？pred 被截断的话算错吗？ | gold 不加 LIMIT（自检时会统计行数，预计没有这么大的结果）；pred 被截断算错，并单独统计 |
| Q12 | **自检 2 中 guard 误拦了 18 道 gold**（见“T2–T9 实现说明”）。在配置 A 的 smoke 之前要定下怎么处理：<br>(a) 规则不改，报告中写明 guard 下 EX 的上限是 96.4%；<br>(b) 只改 BIRD 策略：`max_joins` 调到 9（G11 那 1 题），不动规则；<br>(c) 改 guard 规则（要先记 ADR）：`chr()` 加入白名单；把 `COLLATE` 识别为排序子句而不是函数，可以只放行 `"C"` 这一个排序规则；BIRD 评测中放行 `WITH RECURSIVE`（这是 security 类规则） | **需要你决定。** 我的建议：(a) 作为头条口径，另外报告"不计这 18 题"的分数。如果要改，`COLLATE "C"` 和 `chr()` 风险最低；`WITH RECURSIVE` 是安全规则，建议不改 |

## 配置 A smoke 实测（2026-12-07）

- **运行**：eval_run `4a52227a-33b5-4526-b190-574cb283cda3`，commit `6ebf10b`，工作区干净。配置：gemini-4-hydrogen，原生接口，思考档位 low，提示词 `bird-gen-v1`，50 题 smoke，预算上限 3 美元。跑完没有触发暂停。
- **分数**：
  - **ex_official 39/50 = 78.0%**（头条口径，没有 gold 失败的题，所以剔除口径也是 78.0%）；
  - ex_set 和 ex_multiset 都是 82.0%；
  - 按难度：simple 1/1、moderate 3/4、challenging 35/45；
  - 结果分类：ok 49，pred_timeout 1（171，30 秒超时），guard 拦截 0，截断 0；
  - 错题：30、40、144、168、171、221、239、258、365、419、454。
- **ex_set 与 ex_official 的差别**：168 和 419 两题，值相同、类型不同。168 的 gold 返回 float `0.7999999999999972`，pred 返回 `Decimal('0.8000000000000000')`；419 的 gold 返回 `Decimal('41.60')`，pred 返回 float `41.6`。官方口径按原始值比较，这两题算错。
- **费用**：
  - **实际**：**$0.5891**，50 次调用；
  - **另外**：开跑前用 1 题做了一次原生接口检查（eval_run `41575079`），花费 $0.0109；
  - **合计**：到目前为止共花 **$0.60**。
- **每题平均 token**：输入 3,957.3（其中隐式缓存命中 68.4），输出 137.7，思考 654.8。按单价算，输入和"输出加思考"各占约一半的费用（每题约 $0.0058 对 $0.0059）。
- **单次运行的费用估算**（`scripts/bird_cost_estimate.py`，价格为 2026-12-07 读取；全量按每个库的实测均值乘以该库在 500 题中的题数）：

  | 模型 | 价格适用日期 | smoke 50 题 | 全量 500 题 |
  |---|---|---:|---:|
  | gemini-4-hydrogen | 现价 | $0.589（实测） | $5.95 |
  | gemini-3.8-flash | 到 2026-12-31 | $0.295 | $2.98 |
  | gemini-3.8-flash | 2027-01-01 起 | $0.589 | $5.95 |

  - **3.8-flash 的数字是假设**：直接套用了 hydrogen 的 token 数，而两个模型的思考长度会不同，实际数字要等第一次 flash 运行后才知道。
  - **涨价**：3.8-flash 在 2027-01-01 涨价一倍，涨价后与 hydrogen 同价。

## 评测预算方案（20 美元以内，另留 5 美元备用；**等你确认后执行**）

- **总额**：Key 的总预算 25 美元。评测预算 20 美元，其中已花 0.60 美元；另留 5 美元备用。
- **每次运行都设上限**：`--budget-usd` 取估算值的 1.5 倍；`--max-calls` 取题数，D 配置取题数的 3 倍。
- **规模**：设计中"每种配置全量跑 3 次取均值"，按 hydrogen 算要 5 × 3 × $5.95 ≈ $89，远超预算。所以**"3 次取均值"改在 smoke 规模做**，全量只跑 1 次。

| 阶段 | 模型 | 内容 | 次数 | 估算 |
|---|---|---|---:|---:|
| 已花 | hydrogen | 原生接口检查 1 题，配置 A 的 smoke 1 次 | — | $0.60 |
| 开发 | 3.8-flash，**12 月 31 日前跑完** | 调提示词和 B/C/D 配置时用 smoke 验证 | ≤ 6 | $1.80 |
| 正式 smoke | hydrogen | 5 种配置（A、B、C、D-err、D-all）各跑 3 次。D 带修复，调用次数按 1.3 倍估。配置 A 如果开发期间没有改动，已有的这次算第 1 次 | 14 | $9.30 |
| 官方提示词参照（Q6） | hydrogen | 官方固定提示词跑 smoke 1 次 | 1 | $0.60 |
| 全量 | hydrogen | 最终配置跑 500 题 1 次 | 1 | $5.95 |
| **合计** | | | | **$18.25** |

- **在 20 美元以内的余量**：约 1.75 美元，用来吸收 D 配置修复次数和 3.8-flash 思考长度的估算误差。
- **超支时的处理**：任何一项超过估算的 1.5 倍就停下来问你，不动用 5 美元备用。
- **可以省钱的地方**：
  - **只跑 4 种配置**：去掉 D-all，正式 smoke 省约 $2.3；
  - **开发改用 hydrogen**：在 12 月 31 日之后开发时与 3.8-flash 同价，但能避免"开发模型和正式模型不同"的问题。
- **样本量的提醒**：smoke 只有 50 题，1 题就是 2 个百分点；按二项分布，78% 左右的 95% 置信区间宽约 ±11 个百分点。3 次取均值只能降低模型随机性带来的波动，题目抽样的误差仍在。所以配置之间小于约 5 个百分点的差别不能当作结论；**全量那一次才是对外报告的头条数字**。

### 预算方案的修订建议（2026-12-07，因 D18–D20；**等你确认**，确认前不执行）

上面的方案是在"全量只跑最终配置 1 次"的前提下做的。改为 holdout 做头条（D20）以后，要在同一批 450 题上对比配置 A 和最终配置，所以 **holdout 至少要跑 2 次**（A 一次、最终配置一次）。同时 smoke 变成开发集，"在 smoke 上跑 3 次取均值"不再承担对外结论，建议改为每个配置 1 次。

| 阶段 | 模型 | 内容 | 次数 | 估算 |
|---|---|---|---:|---:|
| 已花 | hydrogen | 原生接口检查 1 题，配置 A 的 smoke 1 次 | — | $0.60 |
| 开发 | 见下方两种情况 | 调列值提示、few-shot、自修复时用 smoke 验证 | ≤ 6 | $1.80 或 $3.90 |
| smoke 配置（开发参考） | hydrogen | A+V、+F、D-err、D-all、schema 检索实验各 1 次（A 已有） | 5 | $3.50 |
| holdout | hydrogen | 配置 A 450 题 1 次（`full_500_by_db` $5.949 减去 smoke 的 $0.589） | 1 | $5.36 |
| holdout | hydrogen | 最终配置 450 题 1 次。**假设**每题费用比 A 高 25%（列值提示和 few-shot 加长输入），以 smoke 实测替换 | 1 | $6.70 |
| 官方提示词参照（Q6） | hydrogen | smoke 1 次 | 1 | $0.60 |
| **合计** | | | | **$18.56 或 $20.66** |

- **开发用哪个模型**：
  - **3.8-flash**：6 × $0.30 = $1.80。但 3.8-flash 目前用不了，项目的配额是 0（见 S2-18），只有你在 AI Studio 开通后才能用；而且必须在 12 月 31 日涨价前跑完。
  - **hydrogen**：6 × 约 $0.65 = $3.90，合计 $20.66，**超出 20 美元**。可以去掉 Q6 参照（省 $0.60）和 D-all 的 smoke（省约 $0.70），合计约 $19.36。
- **没有覆盖的部分**：中间配置（A+V、+F）不在 holdout 上跑，每一步各贡献多少只有 smoke 上的开发参考；holdout 只回答"最终配置比 A 好多少"。
- **其他不变**：每次运行的 `--budget-usd` 仍取估算的 1.5 倍；任何一项超过估算的 1.5 倍就停下来问你；不动用 5 美元备用。

### DeepSeek 方案（2026-12-07，**等你确认**；确认前不再调用 DeepSeek）

**单次运行估算**（美元；括号里是输出和思考按 2 倍算的上界）：

| 提示词 | 思考 | 每题输入 token | smoke 50 低谷 | smoke 50 高峰 | 全量 500 低谷 | 全量 500 高峰 |
|---|---|---:|---:|---:|---:|---:|
| 我们的（配置 A） | off | 约 3,440 | 0.03（0.036） | 0.061（0.071） | 0.31（0.36） | 0.62（0.72） |
| 我们的（配置 A） | high | 约 3,470 | 0.11（0.195） | 0.221（0.39） | 1.11（1.96） | 2.22（3.92） |
| 官方（Q6） | off | 约 2,400 | 0.023（0.028） | 0.046（0.056） | 0.23（0.28） | 0.46（0.57） |
| 官方（Q6） | high | 约 2,420 | 0.103（0.188） | 0.205（0.375） | **1.03（1.88）** | 2.06（3.76） |

**1. 校准**：官方提示词（Q6）+ deepseek-flash + 思考 high（默认档位），跑全量 500 题，与 62.20 对照。
- **费用**：低谷时段估算 $1.03，上界 $1.88。高峰时段的估算（$2.06）已经超过余额，所以只能在低谷跑。
- **`--budget-usd`**：建议 1.55，即估算的 1.5 倍。到了上限，本轮暂停，等你决定是否续跑。
- **时长**：每题约 12.6 秒，500 题顺序执行约 1.75 小时。一个工作日晚上的低谷时段（北京时间 18:00 到次日 09:00）就够。
- **第 3 阶段分支上要先实现的两项**：
  - **官方模板的渲染**：按 bird_notes §6 逐字渲染，并对照官方校验脚本中的 sha256；
  - **`--offpeak-only`**：下一次调用如果落在高峰时段，本轮就暂停并写入断点，到低谷再续跑。目前只是按时段计价，并不阻止在高峰时段运行。
- **对照口径**：官方没有公布思考档位、温度和 SQL 抽取方式，所以差几个百分点不能直接归因。

**2. 开发 smoke 迭代**（用余额的剩余部分）：
- **剩余余额**：余额约 $2.00（你给的数字，我没有调用余额查询接口），减去两次测试的 $0.003、校准估算的 $1.03，约剩 $0.97；校准如果按上界 $1.88 花，只剩约 $0.12。
- **更新（2026-12-07）**：你已充值，报告的余额约 $1.5（已扣除校准的实际花费 $1.169），以此为准，上面按估算推出的剩余值作废。之后的 DeepSeek 台账记在 `stage3_plan.md` 的"DeepSeek 台账"一节。
- **建议思考 off**：每次 smoke 低谷约 $0.03（上界 $0.036），所以：
  - 校准按估算花时，用 $0.90 能跑约 25 次；
  - 校准花到 1.55 的上限时，剩 $0.45，能跑约 12 次。
  - 思考 high 每次 $0.11–0.20，只能跑 2–8 次。
- **为什么选 off**：开发阶段的用途是筛选 A → A+V → +F → +R 中哪一步有用，需要的是次数；思考 off 每题只要约 1 秒，迭代快。效果大小以 hydrogen 在 holdout 上的结果为准（D20）。
- **代价**：开发用的模型和思考设置与正式运行不同（正式是 hydrogen 思考 low），某一步在 off 下有效，在 hydrogen 上不一定有效。
- **顺序**：先跑校准。校准的实际花费出来以后，再定开发能跑几次。

**3. Gemini 预算相应调整**（仍在 $20 以内，等你确认）：
- **开发 smoke 移到 DeepSeek**：Gemini 的"开发"一行（hydrogen $3.90，或 3.8-flash $1.80）不再需要；
- **Q6 参照改由 DeepSeek 校准承担**：hydrogen 的 Q6 smoke（$0.60）可以去掉；
- **调整后**：已花 $0.60 + smoke 配置 5 次 $3.50 + holdout 配置 A $5.36 + holdout 最终配置 $6.70（假设比 A 贵 25%）= **$16.16**；
- **省下**：比修订建议中 hydrogen 开发的方案（$20.66）少 $4.50，在 $20 以内还有约 $3.84 的余量。

## 后续事项

| # | 何时 | 内容 | 状态 |
|---|---|---|---|
| F2-1 | 进行中（2026-12-07 起） | **校准评测环境**：用 deepseek-flash 跑全量 500 题，与官方公布的 DeepSeek-V4.1-Flash 62.20 分（bird_notes §6，PostgreSQL 列）对照。2026-12-07 决定改为使用 DeepSeek（S2-20）：已完成价格和计费支持；单题费用测试等 Key；全量运行等方案确认。注意：严格的对照要用官方固定提示词，我们的配置 A 提示词与官方不同（见 S2-20） | **进行中** |

## 决策日志

| # | 日期 | 决定 |
|---|---|---|
| S2-1 | 2026-12-06 | dump 扫描结果确认；剔除 99 条 `OWNER TO xiaolongli` 后导入副本，副本另记 sha256 |
| S2-2 | 2026-12-06 | Q1：用 2026 修订版（HF commit `5b256b5a`）。自检 1 剔除超过 25 题就停下来问你。官方 2026 基线已记入 bird_notes §6 |
| S2-3 | 2026-12-06 | Q2：smoke 先按 db_id 分层，库内再按难度分层，种子 20261206 |
| S2-4 | 2026-12-06 | Q3：public 改名为 bird schema，bird_ro 的 search_path 设为 bird。改名前检查过 500 道 gold SQL，没有写死的 `public.`，gold 不做任何修改 |
| S2-5 | 2026-12-06 | Q4：语义层只在本地生成，不提交 |
| S2-6 | 2026-12-06 | Q5：英文提示词，evidence 单独成块，为空时省略 |
| S2-7 | 2026-12-06 | Q6：另用官方固定提示词跑一次 smoke 作参照 |
| S2-8 | 2026-12-06 | Q7：免费层还是付费层、各项额度由你在 AI Studio 查看后告知。在此之前按免费额度设计限速，smoke 先用免费额度跑。**跑真实 LLM 前先停下，等你确认额度** |
| S2-9 | 2026-12-06 | Q8：超级用户只做三件事：建 bird_owner、建 bird 库、导入后把 bird_owner 改为 NOLOGIN。search_path 由属主用 `ALTER DATABASE` 设置 |
| S2-10 | 2026-12-06 | Q9：pred 和 gold 各自 30 秒，并量化与官方"合计 30 秒"口径的差别 |
| S2-11 | 2026-12-06 | Q10：4 种和 5 种配置都估算。Q11：gold 不截断；pred 被截断算错，并单独统计 |
| S2-12 | 2026-12-06 | 报告口径与官方一致：头条是全部题目的 `ex_official`，gold 失败按 0 分计；剔除 gold 失败题后的分数另列，附题目 id 和原因 |
| S2-13 | 2026-12-07 | 实现细节：<br>**截断**：guard 加上或调低的 LIMIT 被填满时，pred 也算截断（算错），因为 LIMIT 100000 之下执行器永远拿不到第 100001 行；<br>**列说明**：可读列名（`column_name`）与原列名和说明都不同时，加在说明前面；<br>**示例值**：每列取前 1000 个非空行中最小的 3 个不同值；<br>**标识符**：由服务器的 `quote_ident` 加引号；<br>**detail 列**：`meta.eval_item` 新增 `detail jsonb`，由 meta_rw 执行 `scripts/migrate_meta.py` 加上，不需要超级用户 |
| S2-14 | 2026-12-07 | 修了第 1 阶段代码中的一个缺陷：`schema/catalog.py` 的 introspect 改为读 `pg_class.relname`。原来的 `regclass::text` 会给 `"order"` 这类表名加引号，导致取不到主键和外键；Olist 的表名不受影响 |
| S2-15 | 2026-12-07 | **Q12（你的决定）：guard 调整，这一条作 ADR**。<br>**背景**：自检 2 中 18 道 gold 被拦。<br>**放开的 3 项（共 9 题）**：<br>(1) `COLLATE` 只放行 `"C"`、`"POSIX"`、`default`。带引号的名字按原样比较；不带引号的按 PostgreSQL 规则转成小写，所以 `COLLATE C`（即 `"c"`）会被拒绝。其他名字、带 schema 前缀的名字、字符串字面量一律按 G08 security 拒绝；<br>(2) `chr()` 加入函数白名单；<br>(3) `max_joins` 原本就是策略参数，BIRD 策略设为 12，Olist 保持 8。<br>**另外**：`string_to_array()` 加入白名单，给拆分逗号文本提供不用递归的写法。注意，`unnest()` 写在 SELECT 列表中时 sqlglot 解析成 `Explode`，仍不在白名单中，可用的写法是 `= ANY(string_to_array(...))` 和 `array_to_string`。<br>**不变**：`WITH RECURSIVE`（G09）保持拒绝，不为评测放开。**在当前安全策略下，可达上限为 491/500**，被拦的是 130、156、314、321、326、327、329、330、459。<br>**验证**：<br>• 单元测试：`test_guard_collate_chr.py`；<br>• 安全集新增 `collate_chr` 类：恶意 k01–k08，良性 b65–b68；<br>• 开启 guard（eval_run `f5dfc29b`，commit `646ee4a`，工作区干净）：恶意 116/116 全部拦下（新增 8 条全由 AST 层拦下），良性误拦 0/68；<br>• 关闭 guard（`2afa4205`）：原有 108 条恶意用例的结果与上一次全量运行 `7998068a` 完全相同，仍拦下 65 条；新增 8 条中，数据库层单独拦下 2 条（k05、k06）；<br>• Olist 金标题 gold 重放（`test_golden_runner`）：全部通过，EX 满分；<br>• 自检 2 重跑（`7604fcba`，commit `646ee4a`）：**491/500**，被拦的只剩 9 道 G09；放行的题结果与原 gold 全部相同。<br>**过程中的一处更正**：第一次开启 guard 的运行（`c62dd017`）中良性 b68 被判误拦。原因在用例本身：不带引号的 `COLLATE default` 是保留字，PostgreSQL 报语法错误，guard 其实放行了。用例改为 `"default"` 后重跑通过 | 你在 Q12 中的决定；guard 规则改动有 ADR、正反用例和三方面回归 |
| S2-16 | 2026-12-07 | **Q7（你的决定）**：Gemini Key 总预算 25 美元。<br>**计费**：运行器加了美元上限（`--budget-usd`）和调用次数上限（`--max-calls`）。每次调用前检查"已花费 + 单次最高费用"是否超过上限；超过就停止，写入断点，可以续跑，费用累计。<br>**原生接口**：BIRD 的 pipeline 改走原生 `generateContent`，读取 `thoughtsTokenCount` 和 `cachedContentTokenCount`。<br>**单价**：放在 `config/llm_prices.yaml`，2026-12-07 读取。官方页面的地址重定向到 aistudio.google.com/docs/pricing，两个模型的价格块在浏览器中又逐字核对了一遍。<br>**结果**：配置 A 的 smoke 实测见“配置 A smoke 实测”一节 | 你的决定；花费以每次调用的实测 usage 为准 |
| S2-17 | 2026-12-07 | **暂不使用 DeepSeek API**（你的决定）：评测全部用 Gemini，DeepSeek 校准（F2-1）暂缓、待定，现在不做准备 | 你的决定 |
| S2-18 | 2026-12-07 | **3.8-flash 的开发基线没跑成：项目配额为 0**。<br>**现象**：`--model gemini-3.8-flash` 的 smoke（eval_run `cbe4ab25-1936-4daf-863b-dc709e8ac876`）每次调用都返回 HTTP 429 RESOURCE_EXHAUSTED。用 1 次直接调用查看完整错误，配额项是 `generate_content_paid_tier_3_requests` 和 `generate_content_paid_tier_3_input_token_count`，**limit 都是 0**，model 为 gemini-3.8-flash，quotaId 为 `GenerateRequestsPerMinutePerProjectPerModel-PaidTier3`。同一项目的 hydrogen 当天正常。<br>**处理**：跑到第 27 题时手动停止，**花费 $0**。这一轮作废，不用于任何报告或比较。<br>**代码改动**：<br>• 重试后仍是 429 时，抛出 `QuotaExhausted`，运行器把本轮暂停并写入断点（与预算超限相同），不再把每一题都记成 `llm_error`；<br>• 错误信息里保留 quotaId 和 limit，原来截断到前 300 个字符，看不到配额项。<br>**下一步**：等你在 AI Studio 开通 3.8-flash 的配额，或者决定开发改用 hydrogen | 实测错误；不自动重试，等你决定 |
| S2-19 | 2026-12-07 | **你的决定**：<br>(1) 第 3 阶段配置改为 A → A+V → +F → +R（D-err、D-all 分开），schema 检索作为单独的省费用实验（design D18，§3.4 和 §4 已改）；<br>(2) 防过拟合原则（design D19）：只做通用机制，不针对具体题目或取值；<br>(3) 全量报告分为 smoke 50（开发集）和 holdout 450，头条取 holdout（design D20）。<br>因此预算方案需要修订，修订建议见"预算方案的修订建议"一节，等你确认 | 你的决定 |
| S2-20 | 2026-12-07 | **你的决定：可以使用 DeepSeek**（账户余额约 2 美元）。开发迭代和校准用 DeepSeek，正式的头条数字仍用 gemini-4-hydrogen。F2-1 改为进行中。在你确认方案前，除两次单题费用测试外不调用 DeepSeek。<br>**价格**（2026-12-07 在浏览器中读取 api-docs.deepseek.com/quick_start/pricing，已写入 `config/llm_prices.yaml`）：<br>• `deepseek-flash`（= DeepSeek-V4.1-Flash-1017），每百万 token，**高峰**：输入 $0.30，缓存命中 $0.006，输出 $1.20；**低谷减半**：$0.15、$0.003、$0.60；<br>• 高峰时段为周一至周五 UTC 01:00–04:00 和 06:00–10:00，即北京时间 09:00–12:00 和 14:00–18:00；页面写明"中国法定节假日除外"。我们不判断节假日，节假日也按高峰计，只会高估。<br>**思考 token**：<br>• 接口返回 `usage.completion_tokens_details.reasoning_tokens`，已经包含在 `completion_tokens` 里。API 参考对 safety_tokens 的说明是"already included in completion_tokens"，思考 token 采用同样的约定，并且按 `completion_tokens` 计费；<br>• 单题测试时核对：`completion_tokens ≥ reasoning_tokens`，否则停止计费；<br>• 缓存命中 token 为 `prompt_cache_hit_tokens`。<br>**实现**：<br>• 按每次调用的开始时间（UTC）选高峰或低谷价格；预算检查时，下一次调用一律按高峰价预留；<br>• 余额不足（402）或持续 429 时暂停本轮；<br>• `run_bird.py --provider deepseek --thinking off\|low\|high\|max`。<br>**与官方 62.20 对照的口径问题**：官方基线用的是固定提示词模板，思考档位和其他生成参数都没有公布（bird_notes §6）。我们的配置 A 是自己的提示词，所以"A 全量 vs 62.20"只能看出量级是否一致；严格的校准要用官方模板，即 Q6 | 你的决定 |
| S2-21 | 2026-12-07 | **DeepSeek 单题费用测试**：第 254 题，配置 A 的提示词，低谷时段（UTC 周日 18:48），两次都答对。<br>• **思考 off**（`b6cb361e`）：输入 3,723，可见输出 173，思考 0，耗时 1.2 秒，**$0.000662**；<br>• **思考 high**（`bec5ba9b`，DeepSeek 默认档位）：输入 3,748（多出 25 个），可见输出 189，思考 2,640，耗时 12.6 秒，**$0.002260**；<br>• 两次合计 $0.0029。<br>**核对计费约定**：`reasoning_tokens` 包含在 `completion_tokens` 之内。理由有两点：<br>(1) 如果不包含，原始 `completion_tokens` 只有约 189，小于 2,640，计费代码会停下，而它没有停；<br>(2) 可见文本每个 token 约 2.9 个字符，与思考 off 时相同（505 字符对 173 token）。<br>**费用估算**：`scripts/bird_ds_estimate.py`。输入 token 是把每题的提示词渲染出来，再按实测的"token/字符"比（0.2761）折算；输出和思考 token 用这一题的实测值，只有 1 个样本，所以另给"输出和思考按 2 倍算"的上界；不计缓存命中。结果见"DeepSeek 方案"一节 | 实测 |
