# BIRD mini-dev 数据核实记录

> 核实日期：2026-12-06（第 2 阶段第一步）。本文中的数字都来自 `data/bird/` 下已下载的文件，用 `scratchpad` 中的一次性脚本统计；需要复现的统计会在 T2（`load_bird.py`）中写成正式代码和测试。
> `data/bird/` 已被 git 忽略（`.gitignore:15`），数据文件不进仓库。

## 1. 来源与版本

| 部分 | 来源 | 版本 | 说明 |
|---|---|---|---|
| (A) 题目 | Hugging Face `birdsql/bird_mini_dev`，按 commit 下载：`resolve/5b256b5a9c17478f06ed6912612e9a14d17065c8/...` | commit `5b256b5a`，lastModified 2026-10-27；manifest 中 `release = "Mini-Dev 1024"`，`revision = colleague_review_fixes_20261025` | GitHub `bird-bench/mini_dev` README 说明以 HF 为权威来源（2026-10-28 更新公告） |
| (B) 数据库 dump、表说明 | `https://bird-bench.oss-cn-beijing.aliyuncs.com/minidev.zip`（GitHub README 的 Download 徽章链接） | Last-Modified 2024-06-20；zip 内文件日期 2024-06-13/19 | **HF 仓库不含数据库**，dump 只在这个包里（另有 Google Drive 包和 2026-10 的 Docker 镜像，未使用） |

- **V1 与 V2**：V2 是 780 题的 LiveSQLBench 版本（2025-07-22 公告），本项目不用。HF 上当前的 500 题（id 0–499）是 V1 的 2026 修订版，`question_id` 与 2024 年版本不对应（见 §4）。
- **2025-07-04 版**：HF 仓库 `archive/bird_mini_dev_2025-07-04/` 中还保留了一份中间版本（PG 文件 283,551 B），本次没有下载。
- **许可证**：CC BY-SA 4.0（HF 数据集卡 `license: cc-by-sa-4.0`；GitHub README 徽章）。要求署名、相同方式共享。仓库不分发数据；如果日后把从 BIRD 派生的内容（如 `semantic/bird/*.yaml`、smoke 题目 id 之外的题目文本）提交进仓库，要在 README 中注明出处和许可证。
- **zip 完整性**：服务器 `Content-MD5: e+ttqxHmXw/eVj5kSh6jGQ==`，即 `7beb6dab11e65f0fde563e644a1ea319`；本地 `md5sum` 与之一致。zip 大小 800,943,648 B，与 `Content-Length` 一致。
- **2026 题目文件**：本地 sha256 `ff8b5617…3c2c`，与 HF `data/manifest.json` 中 `files.postgresql.sha256` 一致。
- **解压**：按白名单只解压所需文件，解压时检查路径不超出目标目录，没有执行包内任何脚本或程序。
  - **解压出的文件**：`MINIDEV_postgresql/BIRD_dev.sql`、`MINIDEV/dev_tables.json`、2024 版 `MINIDEV/mini_dev_postgresql.json` 和 `mini_dev_postgresql_gold.sql`，以及 75 个 `database_description/*.csv`，放在 `data/bird/minidev_2024/`。
  - **zip 原包**：保留在 `data/bird/zip/`。
  - **sha256**：所有文件的 sha256 见附录 A。

本地目录：

```
data/bird/
├─ hf_5b256b5a/        # (A) 2026 修订版题目，按 HF commit 命名
├─ zip/minidev.zip     # (B) 原包，校验用
└─ minidev_2024/       # 从 (B) 按白名单解压
```

## 2. 题目文件（2026 修订版，主用候选）

`hf_5b256b5a/data/mini_dev_postgresql.jsonl`，500 行，每行一个 JSON。

| 字段 | 类型 | 说明 |
|---|---|---|
| `question_id` | int | 0–499，连续且唯一；三种方言共用同一套 id |
| `db_id` | str | 11 个库之一 |
| `question` | str | 英文题目，平均 364 字符；很多是带业务背景的口语长句 |
| `evidence` | str | 外部知识提示，平均 86 字符；**135 题为空字符串**（2026 修订"删除了提供多余 schema 链接、查询计划或答案的 evidence"） |
| `SQL` | str | PostgreSQL 方言的 gold SQL，平均 478 字符，最长 3123 |
| `difficulty` | str | simple / moderate / challenging |

**难度分布与 GitHub README 中的统计（30% / 50% / 20%）不一致**，README 的统计描述的是 2024 版：

| 难度 | 2026 修订版 | 2024 版 |
|---|---|---|
| simple | 8 | 148 |
| moderate | 32 | 250 |
| challenging | 460 | 102 |

按库分布（2026 / 2024）：

| db_id | 2026 | 2024 |
|---|---|---|
| thrombosis_prediction | 86 | 50 |
| card_games | 69 | 52 |
| formula_1 | 55 | 66 |
| superhero | 50 | 52 |
| california_schools | 49 | 30 |
| financial | 46 | 32 |
| student_club | 37 | 48 |
| toxicology | 32 | 40 |
| codebase_community | 31 | 49 |
| european_football_2 | 31 | 51 |
| debit_card_specializing | 14 | 30 |

**gold SQL 特征**（用 sqlglot 解析统计，两版都全部能解析）：

| 特征 | 2026 | 2024 |
|---|---|---|
| 含 CTE | 150 | 6 |
| 含窗口函数 | 25 | 5 |
| 含 UNION/EXCEPT/INTERSECT | 24 | 3 |
| 含子查询 | 206 | 59 |
| 有 ORDER BY 但没有 LIMIT | 133 | 9 |
| 用到 `CURRENT_TIMESTAMP` / `CURRENT_DATE` / `AGE` | 0 | 9 / 2 / 2（结果随运行日期变化） |

**其他文件**：
- `manifest.json`：
  - 官方记录：在当前哈希下执行了 1500 条 gold SQL（3 种方言），0 错误，全部返回非空结果；
  - 跨方言结果比对的浮点容差 0.001 只用于官方核对三种方言是否一致；
  - 数据集卡要求评测用"原始的严格 EX"。
- `baseline_inference/prompt_template.txt`：官方固定提示词，包括数据库引擎、带注释和示例值的 `CREATE TABLE` schema、题目和 evidence，并要求"逐步思考"后在 sql 代码块中给出答案。
- `baseline_inference/schemas/postgresql.json`：每个库一段 schema 文本。最短的是 toxicology（1,496 字符），最长的是 european_football_2（15,163 字符）。按 500 题累加，schema、题目和 evidence 平均每题约 7,600 字符。

## 3. PostgreSQL dump 结构（`BIRD_dev.sql`）

- **来源**：pg_dump 14.12（Homebrew），纯 SQL 格式，1,001,882,533 B，3,902,543 行，全部是合法的 UTF-8。
- **schema**：11 个库的 75 张表**全部平铺在 `public` schema 中**，没有 `CREATE SCHEMA`。
  - **表名**：两两不重复，与 `dev_tables.json` 的 75 张表一一对应（比较时转成小写）。
  - **按 `db_id` 归属**：用 `dev_tables.json` 确定，见下表。
  - **跨库**：两版 gold SQL 都没有引用题目 `db_id` 以外的表。
- **扩展**：不需要任何扩展，dump 中没有 `CREATE EXTENSION`。
- **对象**：
  - 75 张表、24 个序列（`ALTER SEQUENCE ... OWNED BY`、`setval`）；
  - 68 个主键、87 个外键（`ALTER TABLE ONLY ... ADD CONSTRAINT`）；
  - 25 个唯一索引（`CREATE UNIQUE INDEX`，sqlite autoindex 转来的）；
  - 24 个列默认值 `nextval(...)`。
  - **数据**：用 75 个 `COPY public.<t> (...) FROM stdin;` 块载入，共 3,898,114 行数据（不含 75 个结束行 `\.`）。
- **标识符**：798 列中有 37 列名含大写或空格，需要加双引号，例如 `frpm."Free Meal Count (Ages 5-17)"`、`examination."ANA Pattern"`。还有表名是保留字：`public."order"`。
- **与题目的静态一致性**：
  - **做法**：用 sqlglot 按 PostgreSQL 规则折叠标识符后，检查两版 gold SQL 引用的表和列是否都在 dump 的 `CREATE TABLE` 中。
  - **结果**：两版都是 0 张未知表、0 个无法解析的列名。
  - **局限**：这只说明 2026 题目的 schema 与 2024 的库一致，不能说明数据值一致。2026 题目是官方在 2026-10 的 Docker 镜像上验证的，那个库的内容是否改过，只能靠自检 1 发现（R2）。

| db_id | 表 |
|---|---|
| california_schools | frpm, satscores, schools |
| card_games | cards, foreign_data, legalities, sets, set_translations, rulings |
| codebase_community | badges, comments, posthistory, postlinks, posts, tags, users, votes |
| debit_card_specializing | customers, gasstations, products, transactions_1k, yearmonth |
| european_football_2 | player_attributes, player, league, country, team, team_attributes, match |
| financial | account, card, client, disp, district, loan, order, trans |
| formula_1 | circuits, constructors, drivers, seasons, races, constructorresults, constructorstandings, driverstandings, laptimes, pitstops, qualifying, status, results |
| student_club | event, major, zip_code, attendance, budget, expense, income, member |
| superhero | alignment, attribute, colour, gender, publisher, race, superhero, hero_attribute, superpower, hero_power |
| thrombosis_prediction | examination, patient, laboratory |
| toxicology | atom, bond, connected, molecule |

### 3.1 dump 安全扫描（把它当作不可信脚本）

- **方法**：纯静态扫描，没有执行 dump 中的任何内容。扫描器模拟 psql 的 `COPY ... FROM stdin` 数据模式：COPY 之后的行都是数据，直到遇到恰好是 `\.` 的一行。数据行之外的每一行按语句类型分类。
- **复核**：另做了一遍残差检查，确认数据行以外每一行的开头都落在下表已知的语句类型里。
- **文件结尾**：扫描到文件末尾时没有停留在数据模式。

| 检查项 | 结果 |
|---|---|
| psql 元命令（`\!`、`\i`、`\copy`、`\connect` 等任何以 `\` 开头的行，数据块之外） | **0** |
| `COPY ... PROGRAM` | **0** |
| `COPY ... TO/FROM` 文件 | **0**（75 条全是 `COPY public.<t> (...) FROM stdin;`） |
| `CREATE/ALTER/DROP ROLE/USER/GROUP` | **0** |
| `ALTER SYSTEM` | **0** |
| `CREATE EXTENSION` | **0** |
| `CREATE FUNCTION/PROCEDURE`、`CREATE LANGUAGE`、`SECURITY DEFINER` | **0** |
| `CREATE TRIGGER/RULE/EVENT TRIGGER` | **0** |
| `GRANT` / `REVOKE` | **0** / **0** |
| `SET ROLE` / `SET SESSION AUTHORIZATION` | **0** |
| `DO` 块 | **0** |
| `CREATE/ALTER/DROP DATABASE`、`DROP`（任何）、`CREATE SERVER/FOREIGN`、`LOAD` | **0** |
| `pg_read_file` / `lo_import` / `lo_export` / `dblink` / `pg_execute_server_program` 等 | **0** |
| `search_path` 相关 | **1**：第 13 行 `SELECT pg_catalog.set_config('search_path', '', false);`，pg_dump 标准头部，只作用于本会话 |
| `SET` | 11 条，都是 pg_dump 标准头部，只作用于本会话：`statement_timeout = 0`、`lock_timeout = 0`、`idle_in_transaction_session_timeout = 0`、`client_encoding = 'UTF8'`、`standard_conforming_strings = on`、`check_function_bodies = false`、`xmloption = content`、`client_min_messages = warning`、`row_security = off`、`default_tablespace = ''`、`default_table_access_method = heap` |
| `ALTER ... OWNER TO` | **99**：全是 `ALTER TABLE public.<t> OWNER TO xiaolongli;`（75 张表、24 个序列），角色名是原作者本机的账号 |
| 其他语句 | `CREATE TABLE` 75、`CREATE SEQUENCE` 24、`ALTER SEQUENCE` 24、`ALTER TABLE`（约束和默认值）179、`CREATE UNIQUE INDEX` 25、`SELECT pg_catalog.setval(...)` 24 |

**对导入的影响**：
1. **`OWNER TO xiaolongli`**：本机没有这个角色，加 `ON_ERROR_STOP` 导入时会在第一条处中止。不能为了导入去建这个角色。建议先把这 99 行精确剔除，生成一份"去属主"副本，单独记录 sha256；剔除时校验只删掉了这 99 行（见 stage2_plan T1）。
2. **`statement_timeout = 0` 等 SET**：只影响导入会话，不改服务器或角色的配置。
3. **`set_config('search_path', '', false)`**：只影响导入会话，dump 中的对象全都写成 `public.` 限定名。
4. **建在 `public` 中**：PG 16 的 `public` schema 属于 `pg_database_owner`，库的属主（计划中的 `bird_owner`）有权在里面建表，导入不需要超级用户。但**现有 guard 的 `FORBIDDEN_SCHEMAS` 包含 `public`**，BIRD 的表放在 public 里会被 G07 全部拦下，这是第 2 阶段需要你决策的问题之一（stage2_plan Q3）。

### 3.1a 导入用副本（2026-12-06 生成）

- **生成方式**：由 `scripts/prepare_bird_dump.py` 生成 `data/bird/import/BIRD_dev.noowner.sql`。
- **大小和 sha256**：1,001,877,351 B，sha256 `4c48a53924ee294a83482e07050f746190cc6ca96b379ddde344afb9dd30dbdd`，已记入 `eval/bird/data_lock.json`。
- **删除的内容**：只删掉了第 35 行到第 2,073 行之间的 99 行 `ALTER TABLE public.<t> OWNER TO xiaolongli;`。
- **核对**：
  - 用独立的 `grep -v` 对原文件做同样的删除，得到的结果与副本逐字节相同（`cmp`）；
  - 对副本重新扫描：危险语句 0 条，`OWNER TO` 0 条；
  - 其余语句计数和 75 张表的 COPY 行数（共 3,898,114 行）都与原文件相同。

### 3.2 表说明 CSV（`database_description`）

75 个文件，与 75 张表一一对应：
- **编码**：52 个是 UTF-8，19 个是带 BOM 的 UTF-8，**4 个不是 UTF-8**：`european_football_2/Player_Attributes.csv`、`european_football_2/Team_Attributes.csv`、`formula_1/qualifying.csv`、`student_club/Budget.csv`。`load_bird.py` 要能回退到其他编码，并记录每个文件用的是哪种编码。
- **列**：`original_column_name, column_name, column_description, data_format, value_description`。字段值常带尾随空格。

## 4. 2024 版与 2026 修订版题目对比

- **2024 版**：`minidev_2024/MINIDEV/mini_dev_postgresql.json`，500 条，字段与 2026 相同。`question_id` 沿用 BIRD dev 的原始编号（5–1533）。
- **2024 版自身的问题**：
  - **id 重复**：只有 498 个不同的 id，137 和 138 各出现两次，而且是两条完全相同的题目（financial）。
  - **gold 文件一致**：`mini_dev_postgresql_gold.sql` 的 500 行与 JSON 中的 SQL 逐条一致。
  - **结果随日期变化**：9 题用了 `CURRENT_TIMESTAMP`，2 题用了 `CURRENT_DATE`，2 题用了 `AGE`。
  - **evidence**：只有 2 题为空。
- **两版不能按 id 对齐**：2026 的 id 0–499 是重新编号的，按位置对齐只有 22 题的 `db_id` 相同。
- **配对方法**：在同一个 `db_id` 内，对每道 2026 题找题干最相似的 2024 题。题干先转小写、合并空白，再用 `difflib.SequenceMatcher` 算相似度。

| 最相似 2024 题的题干相似度 | 2026 题数 |
|---|---|
| ≥ 0.95（题干相同） | 13 |
| 0.6–0.8（同一意图的改写） | 12 |
| < 0.6 | 475 |

- **抽样核对**：`< 0.6` 的部分抽看了 2026 第 80、160、240、320 题，都是与配对到的 2024 题完全不同的新问题。
- **结论**：2026 修订版不是在 2024 版上逐题修正，**约 95% 是新题**。新题干更长，常带业务背景；evidence 被删减；难度标注 92% 是 challenging；gold SQL 明显更复杂。
- **题干相同的 13 题**：全部改了 evidence，其中 6 题同时改了 SQL，难度没变。
- **相似度 0.6–0.8 的 12 题**：题干、evidence、SQL 都改了。

25 道有对应关系的题如下：

| 2026 id | 2024 question_id | db_id | 题干相似度 | 改动字段 | 难度 2024→2026 |
|---|---|---|---|---|---|
| 3 | 48 | california_schools | 1.00 | evidence, SQL | moderate→moderate |
| 6 | 77 | california_schools | 1.00 | evidence | moderate→moderate |
| 7 | 85 | california_schools | 1.00 | evidence | moderate→moderate |
| 54 | 379 | card_games | 1.00 | evidence | simple→simple |
| 57 | 415 | card_games | 1.00 | evidence, SQL | challenging→challenging |
| 59 | 472 | card_games | 1.00 | evidence | moderate→moderate |
| 118 | 544 | codebase_community | 1.00 | evidence | moderate→moderate |
| 164 | 1036 | european_football_2 | 1.00 | evidence, SQL | challenging→challenging |
| 166 | 1042 | european_football_2 | 1.00 | evidence, SQL | challenging→challenging |
| 247 | 994 | formula_1 | 1.00 | evidence, SQL | challenging→challenging |
| 300 | 1381 | student_club | 1.00 | evidence, SQL | moderate→moderate |
| 333 | 730 | superhero | 1.00 | evidence | challenging→challenging |
| 474 | 243 | toxicology | 1.00 | evidence | moderate→moderate |
| 249 | 1011 | formula_1 | 0.71 | question, evidence, SQL | challenging→challenging |
| 298 | 1359 | student_club | 0.71 | question, evidence, SQL | challenging→challenging |
| 170 | 1107 | european_football_2 | 0.70 | question, evidence, SQL | moderate→moderate |
| 337 | 760 | superhero | 0.70 | question, evidence, SQL | challenging→challenging |
| 0 | 12 | california_schools | 0.68 | question, evidence, SQL | moderate→moderate |
| 4 | 50 | california_schools | 0.68 | question, evidence, SQL | simple→simple |
| 124 | 694 | codebase_community | 0.65 | question, evidence, SQL | moderate→moderate |
| 246 | 962 | formula_1 | 0.65 | question, evidence, SQL | challenging→challenging |
| 123 | 685 | codebase_community | 0.63 | question, evidence, SQL | moderate→moderate |
| 197 | 116 | financial | 0.63 | question, evidence, SQL | challenging→challenging |
| 475 | 247 | toxicology | 0.63 | question, evidence, SQL | challenging→challenging |
| 61 | 518 | card_games | 0.61 | question, evidence, SQL | moderate→moderate |

**退路**：如果 2026 题目在 2024 的库上自检 1 失败较多，可以退回"2024 版题目 + 2024 的库"这一套配套数据（同一个 zip 中的文件）。但 2024 版有 id 重复和随日期变化的 gold SQL，需要先处理，且与官方当前排行榜不可比。

## 5. 官方 EX 的计算方式

- **代码**：读的是 GitHub `bird-bench/mini_dev` commit `1c49a375e7`（2026-10-29）中的 `evaluation/evaluation_ex.py`、`evaluation_utils.py` 和 `run_evaluation.sh`。HF 数据集卡要求用"原始的严格 EX 指标"，`manifest.json` 中的 0.001 容差只用于官方核对三种方言是否一致。
- **判定**（`evaluation_ex.py:18-22`）：`calculate_ex` 为 `1 if set(predicted_res) == set(ground_truth_res) else 0`。

| 问题 | 官方做法 | 代码位置 |
|---|---|---|
| 行集合？ | 是。`cursor.fetchall()` 得到元组列表，转成 `set` 比较 | `evaluation_ex.py:20`，`evaluation_utils.py:61-64` |
| 忽略顺序？ | 忽略，`ORDER BY` 不影响结果 | 同上 |
| 忽略重复？ | 忽略，`set` 会去重 | 同上 |
| 列顺序、列名 | 列顺序有影响（元组按位置比较）；列名不参与比较 | 同上 |
| 浮点数 | **不做任何舍入或容差**，按 Python 值精确相等。PG 驱动 psycopg2 把 `numeric` 返回为 `Decimal`，`double precision` 返回为 `float`。`Decimal('1.50') == Decimal('1.5')` 成立；`Decimal('0.1') == 0.1` 不成立 | `evaluation_utils.py:57-67` |
| NULL | 变成 Python 的 `None`，`None == None` 成立，所以两边同一位置都是 NULL 就算相等（与 SQL 的三值逻辑不同） | 同上 |
| 布尔值 | `True == 1`，`hash(True) == hash(1)`，所以布尔值和整数 1/0 视为相等 | Python 语义 |
| 空结果 | `set() == set()`，两边都为空算正确（manifest 说明 2026 的 gold 全部返回非空） | — |
| 超时 | `func_timeout(meta_time_out=30.0)` 包住整个 `execute_sql`：连接、执行 pred、执行 gold、断开，**总的墙钟时间超过 30 秒就算 0 分**。服务器端没有设 statement_timeout | `evaluation_ex.py:28-38`，`run_evaluation.sh:4` |
| pred 报错 | 任何异常都算 0 分 | `evaluation_ex.py:39-41` |
| gold 报错 | **同样算 0 分，不剔除**：pred 和 gold 在同一个 try 中执行 | `evaluation_utils.py:57-67` |
| 执行顺序 | 同一个连接中先执行 pred，再执行 gold，不回滚（psycopg2 默认开启事务）；pred 报错后整题算 0，gold 不再执行 | 同上 |
| 连接 | `dbname=bird user=postgres`，即超级用户、单个 `bird` 库；所有题都连这个库，不按 `db_id` 切换 | `evaluation_utils.py:20-26` |
| 分难度统计 | 按 jsonl 的行顺序与结果对齐，分 simple / moderate / challenging / total 报告 | `evaluation_ex.py:69-106` |

**与本项目的 ex_set / ex_multiset 对照**（第 1 阶段 `golden.py`）：

| 方面 | 官方 EX | 我们的 ex_set | 我们的 ex_multiset |
|---|---|---|---|
| 集合 / 多重集 | 集合 | 集合 | 多重集（行的出现次数也要相同） |
| 顺序 | 忽略 | 忽略 | 忽略（`ex_ordered` 才比较顺序） |
| 数值 | 原始 Python 值精确相等，`Decimal` 与 `float` 可能不相等 | 一律转成 float 后舍入到 6 位小数，**比官方宽松** | 同 ex_set |
| 布尔值 | `True` 等于 `1` | 加了标签，`True` 不等于 `1`，**比官方严格** | 同 ex_set |
| 日期时间 | Python 对象相等 | 转成 ISO 文本比较，效果基本相同 | 同 ex_set |
| gold 失败 | 算 0 分 | 第 1 阶段 gold 失败直接报错中止 | — |

**结论**：BIRD 的头条指标用新实现的 `ex_official`，严格复现官方的比较方式：
- **比较**：直接用 psycopg 返回的原始 Python 值做 `set` 比较，不做任何规范化；
- **对齐官方的两点**：gold 失败的题在官方口径下算 0 分，再单独报一个"剔除 gold 失败题"的口径；超时 30 秒包含 pred 和 gold 两次执行的时间（可配置）；
- **辅助指标**：`ex_set` 和 `ex_multiset` 照旧计算，作为辅助指标。

psycopg 3 与 psycopg2 对 `numeric` 和 `float8` 的类型映射相同，都返回 `Decimal` 和 `float`。stage2_plan T5 会用单元测试固定上述每一条规则。

## 6. 官方公布的 2026 修订版基线（供 Q6 对照）

- **来源**：HF 数据集卡（commit `5b256b5a` 的 `README.md`，§"Baseline results"）。
- **适用范围**：GitHub README 中 "Baseline performance on Mini-Dev Dataset" 那张表（mixtral-8x7b、gpt-35-turbo-instruct 等）是 2024 版的数据，HF `archive/README.md` 明确说旧表"不得当作当前标注的结果"。所以 **2026 修订版只有下面这一套官方基线**。
- **指标**：EX（%），每种方言 500 题；Overall 是三种方言共 1,500 个答案的 EX，等于三者的平均值。

| 模型 | PostgreSQL | Overall |
|---|---:|---:|
| Empirical Upper Bound | 97.00 | 96.80 |
| GPT-6.1 Sol | 89.00 | 87.27 |
| Claude Opus 5.5 | 87.00 | 87.13 |
| Claude Sonnet 5.5 | 85.60 | 84.20 |
| Qwen3.8-Flash-Next | 67.80 | 68.33 |
| DeepSeek-V4.1-Flash | 62.20 | 59.67 |
| Claude Haiku 5.5 | 58.60 | 57.80 |
| GPT-6 Luna | 51.80 | 52.27 |
| GLM-5.3 | 48.40 | 49.40 |
| Qwen3.6-35B-A3B | 20.00 | 21.13 |

- **Empirical Upper Bound**：在某一方言下，只要有一个被评测的模型答对，这道题就算对。PostgreSQL 的 97.00% 意味着 500 题中有 15 题没有任何一个列出的模型答对。
- **提示词**：
  - **模板**：固定模板 `baseline_inference/prompt_template.txt`，sha256 `62b75a14…176a`。
  - **schema**：来自 `baseline_inference/schemas/postgresql.json`，sha256 `32b57c6e…0799`。
  - **校验**：这两个哈希与官方校验脚本 `validate_baseline_inference.py` 中写死的 `TEMPLATE_SHA256` 和 `SCHEMA_SHA256['postgresql']` 一致，也与我们下载的文件一致（附录 A）。
  - **渲染规则**（校验脚本第 65–67 行）：
    - `question_block` 由 evidence、换行、题目依次拼成，**evidence 在题目前面**；evidence 为空时只有题目；
    - 再用 `template.format(engine="PostgreSQL", schema=schemas[db_id], question_block=block)` 渲染。
  - **可以逐字复现**：所以 Q6 的"官方提示词"运行能用已下载的文件逐字渲染出官方的输入，不需要再下载 5 MB 的 `baseline_inference/mini_dev_postgresql.jsonl`。
- **官方没有公布的信息**：
  - **生成参数**：温度、思考档位、最大输出长度、重试次数和 SQL 的抽取方式都没有写；
  - **Gemini**：表中没有任何 Gemini 模型。
- **可比性**：
  - **Q6 的官方提示词运行**：与官方模板相同，但模型不同，可以与表中的数字**大致比较**。抽取方式和生成参数可能与官方不同，所以不能当作排行榜成绩。
  - **配置 A**：提示词与官方不同。

## 7. 风险与待确认

- **R2（数据版本）**：
  - **已核实**：2026 题目来自 HF commit `5b256b5a`，dump 来自 2024-06 的 zip；静态检查 schema 一致。
  - **数据值（2026-12-07 已核实）**：自检 1 中 500 道 gold 在我们的导入上全部执行成功，结果可以复现，剔除 0 题。详见 stage2_plan“T2–T9 实现说明”。
- **难度分层**：2026 版 92% 是 challenging，按难度分层抽 50 题会是 1 / 3 / 46，几乎等于不分层（stage2_plan Q2）。
- **与官方排行榜的可比性**：HF 数据集卡的基线 EX 用的是官方固定提示词。我们配置 A 的提示词不同，结果只能作参考，不能直接比较。
- **免费层数据使用**：HF 数据本身是公开的。但 Gemini 免费层的定价页写明，免费层请求会被"用于改进产品"（Used to improve our products: Yes）。我们只发送 BIRD 的公开题目和 schema，不涉及 Olist 以外的私有数据，但仍需你知悉。

- **locale（2026-12-07 已实测）**：bird 库的 locale 是 `C`。8 道 gold 自己在 ORDER BY 中写了 `COLLATE "C"`，说明官方也依赖按字节排序。实测改用 ICU 的大小写规则和排序后，500 道 gold 的结果都不变（`eval/bird/locale_check.json`）。
- **guard 与 gold 的冲突**：自检 2 中有 18 道 gold 被 guard 拦下：9 道用了 `WITH RECURSIVE`，8 道用了 `COLLATE` 或 `chr()`，1 道有 9 个 JOIN。处理方式待定（stage2_plan Q12）。

## 附录 A：sha256

| 文件（相对 `data/bird/`） | 字节 | sha256 |
|---|---|---|
| `zip/minidev.zip` | 800,943,648 | `cc48ba16838204e4e214512030cb572eeb5f7bcdd999bae4b9b6ff12ec13b92f` |
| `hf_5b256b5a/baseline_inference/prompt_template.txt` | 1,071 | `62b75a140957583fb04f9cfa8962f704332f3e3cb437ddd2784783e9ee7b176a` |
| `hf_5b256b5a/baseline_inference/schemas/postgresql.json` | 79,957 | `32b57c6e29601c6b6da629f38472c63b057279a14c4bb2678a20d4663a1d0799` |
| `hf_5b256b5a/data/manifest.json` | 2,195 | `66ddb0e39e4ee6a443abff8e8f915674ec1602a36e9f1c763f4750414bcf4611` |
| `hf_5b256b5a/data/mini_dev_postgresql.jsonl` | 524,715 | `ff8b561724d8e643bc906434e9e612cc43a782a385764f1c288ffe82c73cbc2c` |
| `hf_5b256b5a/README.md` | 6,442 | `ca606afa71af7ed78b6cb72dccb9108d28ff8e3eaefc521cec044337b5e2d639` |
| `minidev_2024/MINIDEV/dev_databases/california_schools/database_description/frpm.csv` | 1,651 | `f2c3fa53a02c5d711866a192f580c6a545389192a096441767f40d72ffa41334` |
| `minidev_2024/MINIDEV/dev_databases/california_schools/database_description/satscores.csv` | 1,057 | `a44145158100894387d05a96987c487e3c83742892b13127b486de309bb8f138` |
| `minidev_2024/MINIDEV/dev_databases/california_schools/database_description/schools.csv` | 11,957 | `f18d96abf47892e4bd8094dd47d6978ea6bbc11821eccdf91f3f54dd1685979f` |
| `minidev_2024/MINIDEV/dev_databases/card_games/database_description/cards.csv` | 9,101 | `41bc566e91e165f43f7484a1d3d3f17e66094e2c0cc3092829366f6e2f019d23` |
| `minidev_2024/MINIDEV/dev_databases/card_games/database_description/foreign_data.csv` | 514 | `ac254726eeb2d0fd574ec64bac31617ac233842623f692469b7569febe9f3310` |
| `minidev_2024/MINIDEV/dev_databases/card_games/database_description/legalities.csv` | 272 | `223def1785f0f6f277db07a7881e8938e4314382697da47c080d14b52f1253e9` |
| `minidev_2024/MINIDEV/dev_databases/card_games/database_description/rulings.csv` | 205 | `c50c64dd4d882a17d1a8478cd48b889103a39464c78f3da5dd904fde966bd3d4` |
| `minidev_2024/MINIDEV/dev_databases/card_games/database_description/set_translations.csv` | 260 | `d6f172ff2add8a399176cdb9ef32a5d60c8cf11186363e6142bb48a09debb2ff` |
| `minidev_2024/MINIDEV/dev_databases/card_games/database_description/sets.csv` | 2,351 | `3679c8051713f1574d40ff6793eaebf590705915d20f086ffe3ee930a4ddbb0e` |
| `minidev_2024/MINIDEV/dev_databases/codebase_community/database_description/badges.csv` | 264 | `a1a7fc9783f11107c6b80adc54d0404a31d7bc162a1f5ae5e246e4852dc41a09` |
| `minidev_2024/MINIDEV/dev_databases/codebase_community/database_description/comments.csv` | 629 | `bd8de09b3eab2b4a1f69d9298460b0f39d919504d5dfb34d00de302b77e520eb` |
| `minidev_2024/MINIDEV/dev_databases/codebase_community/database_description/postHistory.csv` | 592 | `053779c106b3bc61da71744e918b321a2436180e5c57ad2a706e9c29fef11e94` |
| `minidev_2024/MINIDEV/dev_databases/codebase_community/database_description/postLinks.csv` | 343 | `789fefbd5b9b8db2653f8079c78325d6e3fd23a2ceff69ed7ee8959674ff014c` |
| `minidev_2024/MINIDEV/dev_databases/codebase_community/database_description/posts.csv` | 1,823 | `33e6883bbadc4fe77b5f4f593f7f23d74c2bc2bc45c8f2086c328beeefeb28e2` |
| `minidev_2024/MINIDEV/dev_databases/codebase_community/database_description/tags.csv` | 381 | `27bc5022eeb20e18dc588a1f3cb63ac2c23720670f003fdd776ae9a5aad0a0d7` |
| `minidev_2024/MINIDEV/dev_databases/codebase_community/database_description/users.csv` | 924 | `69d3297922932d9b39eb56e673606ba56fb3474a650fe417ea32d4d627160014` |
| `minidev_2024/MINIDEV/dev_databases/codebase_community/database_description/votes.csv` | 389 | `9c3856469bc9fd563d86f7062bfb9d632c6e98ae42fd7c52117e0be15e9e7ccf` |
| `minidev_2024/MINIDEV/dev_databases/debit_card_specializing/database_description/customers.csv` | 208 | `fd1ff06796da13f6331801dba2a24536fd0aed887cde2a8d08cd03530de88f2d` |
| `minidev_2024/MINIDEV/dev_databases/debit_card_specializing/database_description/gasstations.csv` | 233 | `4e44804b860c9fe412dd8872a4f53fc0e1094035ecc027fac4d9477d05766199` |
| `minidev_2024/MINIDEV/dev_databases/debit_card_specializing/database_description/products.csv` | 158 | `b61419d9b6481b170230a302c313fd787b5f0291f9a1a15fb3a55eb6d4f5f538` |
| `minidev_2024/MINIDEV/dev_databases/debit_card_specializing/database_description/transactions_1k.csv` | 445 | `08bed279bc784952f1e17c97b290cf869ede6f9ea0914641052546408626b0af` |
| `minidev_2024/MINIDEV/dev_databases/debit_card_specializing/database_description/yearmonth.csv` | 179 | `7faf48ff08295935610dc07b33596028483f8270dd1ace0c6a512ae65f8a2e16` |
| `minidev_2024/MINIDEV/dev_databases/european_football_2/database_description/Country.csv` | 149 | `e74aa65527321782a69ec5fdc68c3993aa6e1e5684426724776b81d12bcbe437` |
| `minidev_2024/MINIDEV/dev_databases/european_football_2/database_description/League.csv` | 206 | `d44bbef373f44c16dee4729012375c1bf901664f1097e3af4bb3dfc973067437` |
| `minidev_2024/MINIDEV/dev_databases/european_football_2/database_description/Match.csv` | 2,962 | `2facc86ec5e869e7bb61b67fa660591c0a4f6291da79125dc2777a2bdafdd4dd` |
| `minidev_2024/MINIDEV/dev_databases/european_football_2/database_description/Player.csv` | 588 | `a7a3cdc5c995227bbfcddf88d789f9244ffcfe0f6aed8aa69fcbef084149b92c` |
| `minidev_2024/MINIDEV/dev_databases/european_football_2/database_description/Player_Attributes.csv` | 4,808 | `d01a00206b4ec6e94435f3af7e5153abca01931c4e93a519bb86ca5bbd42b46c` |
| `minidev_2024/MINIDEV/dev_databases/european_football_2/database_description/Team.csv` | 408 | `104e03607f09cb41deddcb24a96add08aa2e9d8fc169454c3091a792df9f81ef` |
| `minidev_2024/MINIDEV/dev_databases/european_football_2/database_description/Team_Attributes.csv` | 3,145 | `3fbad7950903c65a467c291282ab90d773a9e517802e0fffad5c5abfa7390840` |
| `minidev_2024/MINIDEV/dev_databases/financial/database_description/account.csv` | 480 | `98f9b72619c30593fadc013efc668d081193f34f2bda1353214c48c8013f03b3` |
| `minidev_2024/MINIDEV/dev_databases/financial/database_description/card.csv` | 415 | `1dd79bf48c7696a5e6c3fc4835c9994b129f58307ad75c2f874f9cd1078fe300` |
| `minidev_2024/MINIDEV/dev_databases/financial/database_description/client.csv` | 252 | `d1ef6f74b4730737517307c2f3b219496af264d83fe3e34f435c078b368dd800` |
| `minidev_2024/MINIDEV/dev_databases/financial/database_description/disp.csv` | 423 | `3b7ade14650a78e7122fdf4f423c4dae241e923d73039c65e5e85b7ac7919ffe` |
| `minidev_2024/MINIDEV/dev_databases/financial/database_description/district.csv` | 1,095 | `6da804294fe9e7f9f8285759b842e39e0c5c8cb10390a93d5e292c2cb28fdc48` |
| `minidev_2024/MINIDEV/dev_databases/financial/database_description/loan.csv` | 630 | `e6f4c7393d3973c9647913206ec4da2b9480bca4a8fb1ed45f4d42c433112756` |
| `minidev_2024/MINIDEV/dev_databases/financial/database_description/order.csv` | 602 | `d01db89f3121b96a8c5876108d835ad0ab8d8bd5e132d9d823d384ae12706476` |
| `minidev_2024/MINIDEV/dev_databases/financial/database_description/trans.csv` | 1,155 | `59efafabbb4347853f29ebfc14fdd18633f724a669e7e26cb7b2ecd628d6c4a2` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/circuits.csv` | 556 | `fd69591f97ae0cb3b36b2d35524f03e5ec250c52358a71b2e41d435f3b2b658d` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/constructorResults.csv` | 289 | `b446078a76a422e9fbbb3246acf18a36bc75a441fac5f907555ac7031834f7d5` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/constructorStandings.csv` | 543 | `d7df8f78744b244375278bb092f8b6d05c9cf4964bdc9cd41eb60261678db861` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/constructors.csv` | 542 | `79eb5ffde214702c1465ffa8584d59d3fc2e6a43fd8c41db91c02402af239dd4` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/driverStandings.csv` | 548 | `3cc467154abbf10dfc7f8ea5fdec512b5674f0683d36b893085a04de5d9aca5e` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/drivers.csv` | 553 | `0444a1610c97dcc1cb1af25a8aed4dc3ca585a0b27f8326d1bb9ffaa6f4e8635` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/lapTimes.csv` | 410 | `6fc86f0867ca9fc350b8583c18a74784d7a2e78afb1bc6462f83e3b7cddf5573` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/pitStops.csv` | 410 | `6c1c7eb14a445b617710ac286e1f5a303e8b808062fa760c2054c276b2b79fab` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/qualifying.csv` | 1,824 | `35b7e1ce9def76a653407a54f2b18901768392d92d1ef2484d24c20077c77e0e` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/races.csv` | 393 | `a8e61de0c7e966c5198c701475d80276065f3a1cf96c3b79051c3541d8fd60d3` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/results.csv` | 1,748 | `7f7cde75b468b8ea135c6ed0872ef30ff715fda691786ca58e70d783b0a23b5d` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/seasons.csv` | 215 | `6a87681dcc94db3f6c81879c8569ec29a966eccc7277aa1d9ad59b16e314e5c9` |
| `minidev_2024/MINIDEV/dev_databases/formula_1/database_description/status.csv` | 200 | `78725236cee342600f862cea296e87a4ea2e047d64d365f594526363f8acde57` |
| `minidev_2024/MINIDEV/dev_databases/student_club/database_description/Attendance.csv` | 319 | `33a5d912e8fea231ecd73d1ee3847433ced7d1768b91866bd1403fb7fd88ea22` |
| `minidev_2024/MINIDEV/dev_databases/student_club/database_description/Budget.csv` | 1,307 | `b9000d8f18b4a1613ea3c1877a41823375c2405647756a694591722ba86e60cd` |
| `minidev_2024/MINIDEV/dev_databases/student_club/database_description/Event.csv` | 641 | `1bf99aa2ce4ae79886eb0d4204e3edd1f0c8c0e44ed427c166f3a1a1af0aec04` |
| `minidev_2024/MINIDEV/dev_databases/student_club/database_description/Expense.csv` | 738 | `b323e60df3ebfa3ec64686a1d76bece0bb94d81cfe5b642a54b6763b67be302d` |
| `minidev_2024/MINIDEV/dev_databases/student_club/database_description/Income.csv` | 522 | `573755cd0f41a5dce3a053eb877a52f101bf21af745aaf83170093aa5a4d0579` |
| `minidev_2024/MINIDEV/dev_databases/student_club/database_description/Major.csv` | 331 | `baca5c68fa1b1c9a427445bd60a1c8702cbdab9d27d5eb0a4304fb7f2ef32e0d` |
| `minidev_2024/MINIDEV/dev_databases/student_club/database_description/Member.csv` | 888 | `1b9dda90d5fdccc4f70f057bf594a6935975e55a9f81d333714d74d1f4d9674a` |
| `minidev_2024/MINIDEV/dev_databases/student_club/database_description/Zip_Code.csv` | 673 | `1c903324ec3ff9decd6abb10ac96e3746e1c1b776a26d3a8d4bf5244c8620ecb` |
| `minidev_2024/MINIDEV/dev_databases/superhero/database_description/alignment.csv` | 1,024 | `ebff59e5832b2870c298d2bbc85607e0f6b93c4921ff4d3265803d02a8796dce` |
| `minidev_2024/MINIDEV/dev_databases/superhero/database_description/attribute.csv` | 482 | `3c6bac9176d61e05ba059e8be6a3d5c5aa6eb743f526f07a1570f172cdbf6c72` |
| `minidev_2024/MINIDEV/dev_databases/superhero/database_description/colour.csv` | 191 | `ba732eddb938dc077cbc3f038057f566f9f12ccb53cc131168a5da538514b9cf` |
| `minidev_2024/MINIDEV/dev_databases/superhero/database_description/gender.csv` | 173 | `7311f964c77b6319184bbfc9ce8cc0ef87a103106bb1d6967461a5c681a3fe08` |
| `minidev_2024/MINIDEV/dev_databases/superhero/database_description/hero_attribute.csv` | 628 | `65af1dfdb96e4ddaba6262f3dffe9f61ea240c31d0ea2122e974d769827f039b` |
| `minidev_2024/MINIDEV/dev_databases/superhero/database_description/hero_power.csv` | 453 | `54eb40baa6b5b726bff28c872478caa8da8500f195239f8c6c3c552797c3794f` |
| `minidev_2024/MINIDEV/dev_databases/superhero/database_description/publisher.csv` | 182 | `232e8656107f426beb3c7a25f1833afb295dbfa2ae3981b2a200f08ed4f1f000` |
| `minidev_2024/MINIDEV/dev_databases/superhero/database_description/race.csv` | 355 | `8eb79fe0d1fc7d5641eff43d34e0e10b89fa726360d913bbee31dd55191064c7` |
| `minidev_2024/MINIDEV/dev_databases/superhero/database_description/superhero.csv` | 1,438 | `503f0a71acd1766923c571865277f81accbf79b2c9d8df4a18439dfe01ec6f44` |
| `minidev_2024/MINIDEV/dev_databases/superhero/database_description/superpower.csv` | 183 | `4edef8900f158238382843e348ff9842991c83f1d384c53bef5dd8cb1e613ee2` |
| `minidev_2024/MINIDEV/dev_databases/thrombosis_prediction/database_description/Examination.csv` | 1,187 | `b563c9030159bf169236e4582b653386bd34706e309227bf5eceb63b91eb0a89` |
| `minidev_2024/MINIDEV/dev_databases/thrombosis_prediction/database_description/Laboratory.csv` | 3,676 | `cf9704e56cf3aca75e38de09277c307a7f0f726301b472254ce66ff4a352ff9f` |
| `minidev_2024/MINIDEV/dev_databases/thrombosis_prediction/database_description/Patient.csv` | 560 | `519838a9f2592760bb26d1fb4f074bc304eee4e7aeaf46d03f652c370230e175` |
| `minidev_2024/MINIDEV/dev_databases/toxicology/database_description/atom.csv` | 538 | `9de75492701c77c1229242e8c3b688ced9eb9095ac59d37361dfb0ec34300245` |
| `minidev_2024/MINIDEV/dev_databases/toxicology/database_description/bond.csv` | 382 | `7d200d38b0dcc07e8fe22718bd6bdb1bdf4b6522b7a84a5d0c95340b6d8cb4bc` |
| `minidev_2024/MINIDEV/dev_databases/toxicology/database_description/connected.csv` | 238 | `589b24206b9f884863ca57f3e339abcb2409a15feeaff0b08afcd955cd211036` |
| `minidev_2024/MINIDEV/dev_databases/toxicology/database_description/molecule.csv` | 293 | `a6ff2966916d03b07fd3ce275823d9ec65abb0b55158e871b07c40972b292d70` |
| `minidev_2024/MINIDEV/dev_tables.json` | 158,301 | `48aa9febe7282d1690f3ed1f222dc040c182df83812ba4e9bee956084d99c8ff` |
| `minidev_2024/MINIDEV/mini_dev_postgresql.json` | 283,540 | `d2731292f20b8d8569cd956dd747ffe1df13cd625076263e38ae9ebcef50b1ab` |
| `minidev_2024/MINIDEV/mini_dev_postgresql_gold.sql` | 109,668 | `8922d94a9ffcd0c4602f0e74290305bb5fced19a2208daef825d8e43c6f0d759` |
| `minidev_2024/MINIDEV_postgresql/BIRD_dev.sql` | 1,001,882,533 | `31b1da211849d24a57c9af7636da46a5b82fc8a3ca1542bb3ebd8775e9a31cec` |

共 85 个文件。解压出的文件在写入时计算 sha256，写完后又从磁盘重新计算了一遍，两次结果一致。
