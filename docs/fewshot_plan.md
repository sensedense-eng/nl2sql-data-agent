# +F few-shot 方案（T5，2026-12-07，**等你确认**；确认前不实现检索、不调用 LLM）

+F 建在配置 A 上（S3-13），A+V 不在链中。

## 1. 示例来源：BIRD train（D8）

| 项 | 值 |
|---|---|
| 文件 | `data/train-00000-of-00001.jsonl`，Hugging Face `birdsql/bird23-train-filtered`，固定 commit `4068469807b255fcfc0816bdd520946fe460d256`，CC BY-SA 4.0（你 2026-12-07 同意下载） |
| 本地 | `data/bird/train/train-00000-of-00001.jsonl`（git 忽略），2,654,294 字节，sha256 `2ee64aa593e1adc59be7d5b9ce2395372a8ee27fdd94a3fb4d2fe09f3cd34bc8` |
| 内容 | BIRD 官方对 train 做质量筛选后的版本：保留 9,428 题中的 6,601 题。每条只有 `db_id`、`question`、`evidence`、`SQL`（SQLite），没有数据库 |
| 未下载 | 字段说明 `train_column_meaning.json`（你的决定）；train 数据库（官方 `train.zip`，8.9 GB） |

示例格式：问题 + evidence + SQL（你的决定），不带 train 库的 schema。

## 2. 处理流水线和各步剩余（实测，`scripts/bird_fewshot_prepare.py`，不调用 LLM）

| 步骤 | 剩余题数 | 说明 |
|---|---:|---|
| 原始 | 6,601 | |
| 去重 | 6,599 | `db_id`、问题、SQL 都相同的 2 条 |
| 泄漏检查 | 6,599 | 见下 |
| sqlglot 转写 SQLite → PostgreSQL | **6,599**（失败率 0.0%） | 转写时不支持的写法直接报错；输出必须能按 PostgreSQL 重新解析 |
| 方言风险过滤 | **5,802** | 见第 3 节 |
| guard（BIRD 策略） | **5,802** | 0 条被拒 |

最终示例池 5,802 条，来自 69 个 train 库，写入 `data/bird/train/fewshot_pool.jsonl`（git 忽略，属 BIRD 派生数据，S2-5）。

### 泄漏检查（mini-dev 的题目只读来做这项检查，不进入示例池）

| 检查 | 结果 |
|---|---|
| train 库与 mini-dev 的 11 个库重名 | **0**（train 69 个库，全部不同） |
| 问题与 mini-dev 的问题相同（忽略大小写和空白） | **0** |
| SQL 与 mini-dev 的 gold 相同（同上） | **0** |
| 问题词集合 Jaccard ≥ 0.8（视为近似重复并排除） | **0** |
| 参考：Jaccard 在 0.6–0.8 之间 | **0** |

### D8 的结论

转写失败率 0.0%，远低于 30% 的阈值，不需要改用人工挑选的约 30 条。**但要注意"转写成功"的含义**：没有 train 数据库，无法执行 SQL，所以这里的"成功"只表示 sqlglot 能解析并生成合法的 PostgreSQL 语法，不保证在 PostgreSQL 上与 SQLite 结果相同。语义风险由第 3 节的方言过滤处理。

## 3. 方言风险过滤

在 SQLite 原文上标记语义可能不同的写法。默认排除；只有 sqlglot 的改写能保持原意的两类保留并标注。

| 类别 | 判定 | 转写后条数 | 仅因此类被排除 | 处理 | 理由 |
|---|---|---:|---:|---|---|
| LIKE | 任何 `LIKE` | 402 | 393 | **排除** | SQLite 的 LIKE 对 ASCII 不区分大小写，PostgreSQL 区分；sqlglot 不改写 |
| 整数除法 | `a / b` 两侧都没有浮点数（无 `CAST AS REAL/FLOAT/DECIMAL`、无小数字面量） | 77 | 70 | **排除** | 两个整数相除会截断；两边列的类型在两种数据库里可能不同 |
| GROUP BY 中未聚合的列 | SELECT 中有列既不在 GROUP BY 中，也不在聚合函数里 | 103 | 95 | **排除** | SQLite 允许（取任意一行），PostgreSQL 报错（除非按主键分组） |
| 日期和时间函数 | `strftime`、`julianday`、`date`、`datetime`、`time`、`unixepoch`、`'now'` | 226 | 213 | **排除** | sqlglot 把 `strftime` 改成 `TO_CHAR(CAST(… AS TIMESTAMP))`，格式码和类型可能不对应；`julianday` 不改写，PostgreSQL 没有这个函数 |
| 字符串拼接 `\|\|` | 任何 `\|\|` | 2 | 0 | **排除** | 两边遇到 NULL 都返回 NULL，但操作数的类型转换规则不同 |
| SUBSTR 负数起点 | `SUBSTR(x, -n)` | 7 | 6 | **排除** | SQLite 从末尾倒数，PostgreSQL 不是 |
| CAST AS REAL | `CAST(x AS REAL)` | 491 | — | **保留，标注** | sqlglot 改成 `DOUBLE PRECISION`；SQLite 的 REAL 也是 8 字节浮点，语义相同。这是 BIRD 中算百分比的标准写法，排除会丢掉大量有用示例 |
| IIF | `IIF(c, a, b)` | 98 | — | **保留，标注** | sqlglot 改成 `CASE WHEN c THEN a ELSE b END`，语义相同 |

- 一条 SQL 可以同时属于几类，"仅因此类被排除"是只命中这一类的条数。合计排除 797 条（12.1%）。
- 抽查过"整数除法"和"GROUP BY 未聚合列"各 3 条，判定符合定义。
- sqlglot 还自动做了两处保持原意的改写：`ORDER BY … DESC` 加上 `NULLS LAST`（SQLite 中 NULL 最小），除法分母包上 `NULLIF(…, 0)`（SQLite 除以 0 得 NULL）。示例池中的 SQL 就是改写后的样子。
- **没有覆盖的风险**：SQLite 的类型亲和（例如文本 `'1'` 与整数 1 相等）需要知道列类型，没有数据库无法检测。

### guard 检查

用 BIRD 策略的设置（schema `bird`、LIMIT 上限 100,000、最多 12 个 join）对每条 PostgreSQL SQL 调用 guard，被拒绝的排除。没有 train 数据库，不知道每个库有哪些表，所以允许的表就是这条 SQL 自己引用的表；其余规则（只读、函数白名单、系统表、复杂度等）全部照常。结果：0 条被拒。示例池存的是转写后的 SQL，不含 guard 加的 LIMIT。

## 4. 检索

- **只从示例池检索**。示例池由 train 文件生成；加载时再检查一遍：池中任何 `db_id` 与 mini-dev 重名就拒绝启动。mini-dev 的题目、evidence、gold 不进入索引，也不作为检索的输入以外的任何用途（检索的输入就是当前这道题的问题和 evidence，与配置 A 看到的相同）。
- **相似度**：BM25，基于"问题 + evidence"的词（与列值提示相同的切词：小写、去重音、按字母数字切分），去掉停用词。纯 Python，结果确定，不需要嵌入模型或额外的 LLM 调用。
- **多样性**：按 BM25 得分取前 k 条，但同一 train 库最多 2 条，SQL 骨架（去掉字面量和标识符后）相同的只取 1 条，避免 k 条示例几乎一样。
- **每题放几个**：**k = 3**。只评估这一个值；k 越大输入越长，在 smoke 的噪声水平下（每对运行 1–4 题翻转）也分辨不出 k = 3 和 k = 5 的差别。
- **trace**：每题记录 `fewshot` 步骤：检索到的示例在池中的行号、BM25 得分、所属 train 库。配置快照记录池文件的 sha256、k、检索参数。

## 5. 提示词组织

在配置 A 的提示词中，schema 之后、evidence 和问题之前加一个块（与列值提示的位置相同，模板中的 `${hints_block}` 换成 `${examples_block}`）：

````
Examples from other databases (they show SQL patterns only; their tables and columns do not exist in this database):

Question: <train 问题>
Evidence: <train evidence>
SQL:
```sql
<转写后的 PostgreSQL>
```

（共 3 条）
````

- 系统提示词不变。块标题明确说明示例来自其他库，避免模型照搬示例中的表名和列名。
- 示例 SQL 用 T1、T2 这类别名，表名不带 `bird.` 前缀，与配置 A 的回复风格可能不同。BIRD 执行时 `search_path = bird`，不带前缀也能执行，guard 也允许。
- 只用于 BIRD。Olist 的 few-shot 如果以后要做，用另外手写的示例，不用 Olist 金标题（金标题是评测集）。

## 6. 对输入 token 和费用的影响（估算）

示例池中每条（问题 + evidence + SQL）平均 328 字符，中位数 311，第 90 百分位 492。按 3 条加格式约 1,100 字符；按之前测得的 0.2761 token/字符，约 **+300 输入 token/题**（上界按第 90 百分位约 +450）。

| 运行 | 配置 A 实测每题输入 | +F 每题输入（估算） | 增幅 | 每次 smoke 增加的费用 |
|---|---:|---:|---:|---:|
| deepseek-flash 思考 off（低谷） | 3,530 | 约 3,830 | +8.5% | 约 +$0.002（每次 A 约 $0.006） |
| gemini-4-hydrogen 思考 low | 3,957 | 约 4,260 | +7.6% | 约 +$0.023（每次 A $0.596） |
| holdout 450 题，hydrogen 最终配置 | | | | 约 +$0.20 |

DeepSeek 的缓存命中会减少：schema 部分仍是同一库共享的前缀，但示例块因题而异，位于 schema 之后，只影响它后面的部分。

## 7. 评估计划（等你确认后执行）

1. 实现检索和提示块；单元测试：检索确定性、多样性规则、mini-dev 库名拒绝、块的格式与长度；离线统计 smoke 50 题的块长。
2. **DeepSeek 开发 smoke**：+F 跑 3 次（思考 off，低谷），与已有的 3 次 A（`0538db80`、`020524a8`、`d9588758`）逐对比较，附噪声基准。guard 文件不变，所以可以直接配对。估算约 $0.02，上限 **$0.04**。
3. **hydrogen 正式 smoke**：+F 跑 1 次，与 A（`7a246b12`）配对。估算约 $0.62，上限 **$0.93**。
4. 报告：配对结果、McNemar p、噪声基准，逐题读 SQL 判断"示例带来的改善 / 干扰"。

## 8. 需要你确认的事

| # | 问题 | 我的建议 |
|---|---|---|
| F-1 | 方言过滤：CAST AS REAL 和 IIF 保留（改写语义相同），其余 6 类排除 | 同意 |
| F-2 | 检索：BM25（问题 + evidence），同库最多 2 条，SQL 骨架去重，k = 3 | 同意 |
| F-3 | 提示块位置和格式（第 5 节） | 同意 |
| F-4 | 评估：DeepSeek 3 次（上限 $0.04）+ hydrogen 1 次（上限 $0.93） | 同意 |
