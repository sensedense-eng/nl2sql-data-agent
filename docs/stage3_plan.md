# 第 3 阶段计划：列值提示 → few-shot → 自修复 → 呈现；schema 检索单独实验

> 2026-12-07 起草。依据：design v0.3.2 §3.4、§4 第 3 阶段（D18–D20），`docs/value_hints_design.md`，stage2_plan 的预算方案和 DeepSeek 方案（S2-20、S2-21）。
> 分支：`stage-3`（从 stage-2 切出，PR #2 合并后已把 main 合并进来）。

## 范围

- **累加配置**（D18）：A → A+V（列值提示）→ +F（few-shot）→ +R（自修复，D-err、D-all 分开报告）。
- **单独实验**：schema 检索（只回答"能省多少输入费用、EX 掉不掉"），不进累加链。
- **呈现**：图表规则、结论文字的数字校验、模板回退（Olist 侧）。
- **自然语言层安全集**：数据内的间接注入、越权，以及自修复引入的风险。
- **正式报告**：smoke 50 是开发集，其余 450 题（holdout）给头条数字（D20）。

不在本阶段：FastAPI / Streamlit / 缓存（第 4 阶段）、MCP（第 5 阶段）。

## 模型和预算的分工（已确认，S2-21 和 2026-12-07 的指示）

| 用途 | 模型 | 设置 | 费用来源 |
|---|---|---|---|
| 校准（F2-1） | deepseek-flash | 官方提示词，思考 high，全量 500，只在低谷时段 | DeepSeek 余额，上限 $1.55 |
| 开发 smoke（每一项改进先在这里验证） | deepseek-flash | 我们的提示词，**思考 off** | DeepSeek 余额，每次约 $0.03 |
| 正式 smoke 和 holdout | gemini-4-hydrogen | 思考 low（与配置 A 相同） | Gemini $16.16 方案 |

Gemini $16.16 方案：已花 $0.60 + smoke 配置 $3.50（A+V、+F、D-err、D-all、schema 检索各 1 次）+ holdout A $5.36 + holdout 最终配置 $6.70。5 美元备用不动；每次运行 `--budget-usd` 取估算的 1.5 倍；任何一项超过估算 1.5 倍就停下来问。

**开发顺序**：每一项先用 DeepSeek（思考 off）跑开发 smoke，与 DeepSeek 上的前一项配对比较；定稿后再用 hydrogen 跑一次正式 smoke。DeepSeek 上的 A 基线也要先跑一次（约 $0.03），否则 A+V 没有同模型的对照。

## 任务拆分

| # | 任务 | 内容 | 依赖 | 状态 |
|---|---|---|---|---|
| T1 | 校准（F2-1） | 官方提示词 + deepseek-flash 跑全量 500，与官方 62.20 对照；第 100 题设检查点 | — | 运行中 |
| T2 | A+V 实现 | 列值索引（BIRD 用 bird_ro；Olist 只索引未启用 RLS 的表）、匹配（精确、包含、模糊）、提示词块（约 400 token 上限）、trace 记录命中 | — | 进行中 |
| T3 | A+V 测试 | 匹配单元测试；Olist 泄露测试（含阳性对照）；BIRD smoke 50 的离线召回率 | T2 | 进行中 |
| T4 | DeepSeek 开发 smoke：A、A+V | 各 1 次，思考 off，配对比较。**等你看完校准报告再跑** | T1、T3 | 等待 |
| T5 | +F few-shot | BIRD train 转写为 PG（限时 1 个工作日，失败率 > 30% 改人工约 30 条，D8）；相似度检索；Olist 示例 | T4 | 未开始 |
| T6 | +R 自修复 | `repair_on_error`、`repair_on_empty` 两个开关；"意图不变"校验；原样返回即停；安全类拒绝不重试 | T5 | 未开始 |
| T7 | schema 检索实验 | 术语表 + BM25（需要分词，见问题 Q3-2）；在当时最好的配置上跑 smoke，报告 EX 和输入 token | T5 | 未开始 |
| T8 | 呈现 | 图表规则、LLM 结论 + 数字校验 + 模板回退 | — | 未开始 |
| T9 | 自然语言层安全集 | 间接注入、越权（含 sp 问 RJ 才有的值）、自修复；写入 `eval_run(kind='security_nl')` | T2、T6 | 未开始 |
| T10 | hydrogen 正式 smoke | A+V、+F、D-err、D-all、schema 检索各 1 次（$3.50） | 各项定稿 | 未开始 |
| T11 | holdout 全量 | 配置 A 450 题 1 次（$5.36）、最终配置 450 题 1 次（$6.70，以 smoke 实测替换估算后再请你确认） | T10 | 未开始 |
| T12 | 第 3 阶段小结 | 由脚本从 `meta.eval_run` 生成数字；头条是 holdout 上 A 与最终配置的配对比较 | T11 | 未开始 |

## 测试清单

### 单元测试（不需要数据库和 LLM）

- `test_value_hints.py`：规范化（大小写、去重音、空白）；候选词（引号、数字、1–3 词 n-gram、停用词、长度下限）；三档匹配和优先顺序；前导零；"A, B" 多值；"城市, 国家"；模糊匹配阈值；常见词只给个数；上限（每列 3 个值、8 列、60 字符、约 1,600 字符）；单引号转义；没命中时整块省略；模板中没有具体取值；索引文件头不符时拒绝加载；建索引账号检查（超级用户、BYPASSRLS、表的属主一律拒绝）；跳过启用 RLS 的表。全部用合成数据，不用 mini-dev 的取值。
- 已有的生成器测试：不开列值提示时，配置 A 的提示词逐字不变。
- T5–T8 各自的测试见 design §4 第 3 阶段表。

### 集成测试（需要数据库，不调用 LLM）

- `test_value_hints_rls.py`：sp 的提示词（去掉题目本身那一段）中不出现只有 RJ 能看到的值；阳性对照：用 rj 对 RLS 表建一份"错误的"索引交给 sp，必须检测出泄露。
- 列值索引在 BIRD 上的建立（bird_ro）：记录耗时、文件大小、列数、值数。

### 离线评估（不调用 LLM）

- `scripts/value_hints_recall.py`：smoke 50 题中，gold SQL 用到的文本取值有多少出现在提示块里；逐题列出 40、144、454（配置 A 的值格式错题）和校准错题第 4 题。

### LLM 运行（手动，调用次数尽量少）

- T4 及以后的每次 smoke，按上面的预算分工。

## 完成标准

- A+V：测试全部通过；Olist 泄露测试（含阳性对照）通过；离线召回率和提示块大小有实测数字；DeepSeek 开发 smoke 上 A 与 A+V 的配对比较写入报告（不论结果好坏照实写）。
- 每一项（A+V、+F、D-err、D-all、schema 检索）都有 1 次 hydrogen smoke，并与前一项配对比较。
- holdout 上 A 与最终配置各 1 次，配对比较写入小结；数字全部由脚本从 `meta.eval_run` 生成。
- 自然语言层安全集的结果写入 `eval_run`。
- Gemini 花费不超过 $16.16 方案（任何一项超过估算 1.5 倍已停下来问过）；DeepSeek 不超过余额。
- CI 通过；push 和合并由你来做。

## 需要你决策的问题

| # | 问题 | 我的建议 |
|---|---|---|
| Q3-1 | 列值提示的参数（每列 3 个值、8 列、约 400 token、模糊阈值 0.8、常见词阈值 50、宽度上限 40 字节）只在 smoke 上调；第一次 DeepSeek 开发 smoke 后如果要改，最多再调 1 轮，然后冻结 | 同意这个上限，避免在 smoke 上反复调 |
| Q3-2 | jieba 没有安装（设计里写的是"已有"，实际不在环境中）。列值提示暂时只从中文题里取拉丁字母和数字词：Olist 中能匹配的值（城市名、品类名）都是拉丁字母，目前没有影响。但 T7 的 BM25 中文检索需要分词 | T7 开始前由你安装 jieba（写进 requirements.in） |
| Q3-3 | 离线召回率的口径：只统计 gold SQL 中与文本列比较的字符串字面量（`=`、`IN`、`LIKE`），数值字面量不计 | 按这个口径，报告中写明 |
| Q3-4 | DeepSeek 开发 smoke 的 A 基线需要先跑 1 次（约 $0.03），作为 A+V 的同模型对照 | 和 A+V 一起跑 |
| Q3-5 | 模糊档阈值：设计定的 0.8 下，一个字母的拼写错误（相似度约 0.5–0.7）基本不会触发，模糊档形同关闭 | 先保持 0.8（保守），看 smoke 中有没有因拼写没命中的题，有再按 Q3-1 的那一轮调整 |
| Q3-6 | 普通英文词带来的噪声（例如校准第 4 题，提示块 8 列都是无关的值）。可以用通用的办法压掉，例如去掉在多张表中都大量命中的词，但这是又一条规则 | 先看 DeepSeek A 与 A+V 的配对结果：如果"原来对、现在错"的题主要是被噪声带偏的，再加这条规则，按 Q3-1 只调一轮 |

## A+V 实现说明（2026-12-07）

### 代码位置

| 文件 | 内容 |
|---|---|
| `src/data_agent/values/index.py` | 规范化、候选词、三档匹配（倒排表 + 词表三元组）、提示块渲染、索引文件读写和文件头校验。不连数据库，不含任何库名、表名或取值 |
| `src/data_agent/values/build.py` | 建索引：账号检查（超级用户、BYPASSRLS、表的属主或属主角色的成员、`SET ROLE` 后的账号，一律拒绝）；从 `pg_class.relrowsecurity` 读取并跳过 RLS 表；只取 text / varchar / char 列；只读事务，单条 30 秒 |
| `src/data_agent/bird/value_index.py` | BIRD：每库一个文件 `data/bird/values/<db>.json.gz`，只接受 bird_ro 建的；数据指纹是 data lock 中导入 dump 的 sha256；列名按语义层的 `sql_name` 写 |
| `src/data_agent/values/olist.py` | Olist：`data/values/olist.json.gz`（已加入 .gitignore），用 agent_sp 建；数据指纹是 `data/raw/*.csv` 的 sha256 汇总 |
| `agent/pipeline.py`、`sql/generator.py` | `Pipeline(value_hints=...)`；提示块放在 schema 之后、evidence 和问题之前；新增 trace 步骤 `value_hints`，记录候选词、全部命中的列（最多 30 个，`shown` 标明是否进了提示块）、每列的值和命中档位；`query_run.config.value_hints` 记录版本、参数和索引 sha256 |
| `eval/run_bird.py --value-hints` | 配置 A+V。不能与 `--prompt official` 同用；`value_hints` 加入 `--resume` 的一致性检查（A 的运行不带这个键，原有断点不受影响） |
| `scripts/build_value_index.py`、`scripts/value_hints_recall.py` | 建索引；离线召回率 |

不开列值提示时，配置 A 的提示词逐字不变（单元测试检查）。

### 索引规模（2026-12-07 实测）

- **BIRD**（bird_ro）：11 个库共 298 列、1,563,642 个不同值，建索引合计约 17 秒，文件合计约 16 MB。最大的是 card_games（68 列、85.6 万个值、9.4 MB）。31 列因平均宽度超过 40 字节被跳过。设计中按 `pg_stats` 估计的是 302 列、约 139 万个值；实测用的是 `avg(octet_length)` 的精确值。
- **Olist**（agent_sp）：11 列、66,194 个值，0.8 MB。自动跳过了 5 张 RLS 表：customers、order_items、order_payments、order_reviews、orders。
- 建 BIRD 索引的时间是 19:25:22–19:26:05 UTC，与校准运行重叠。对校准的影响见校准报告。

### 与设计的偏差（都是通用规则，在 smoke 上实测后定下）

1. **覆盖率**：包含档和模糊档的命中，要求候选词至少占该值词数的 1/3（`min_coverage` = 0.33）。同一列内按"档位、覆盖率、候选词长度、行数"排序。
   - **原因**：按设计原样实现（v0）时，"school""average""type" 这类普通词会命中长名称中的一个词，占满 8 列。
   - **smoke 50 上的对比**：召回不变（49/60）；有提示块的题，平均长度从 572 字符降到 521 字符，最长从 1,572 降到 1,237。
2. **结尾的统计**：列出命中值最多的 3 个候选词及各自的命中值个数，例如 `values matching "x": 74, "y": 4`。原来只写一个总数和两个候选词，看不出总数主要来自哪个词。
3. **前导零**：规范化后相同但写法不同的值（如 `'0123'` 与 123）归入包含档，并在行尾注明题中的写法，与设计表一致。
4. **模糊档基本不会触发**：按 pg_trgm 的算法，6 个字母的词错一个字母，相似度约 0.67，低于设计定的 0.8，所以模糊档实际上很少起作用。参数暂按设计保留 0.8，见 Q3-1。
5. **中文分词**：jieba 不在环境中，中文题只取其中的拉丁字母和数字词，见 Q3-2。

### 测试结果

- `tests/unit/test_value_hints.py`：35 项全部通过，全部用合成数据。
- `tests/integration/test_value_hints_rls.py`：3 项通过。
  - 只有 RJ 能看到的值 |S| = 106,934。
  - 按固定种子抽样 408 个探测值（城市 8、id 200、评论片段 200），sp 的提示词中出现 0 个。
  - 阳性对照：用 agent_rj 建、包含 RLS 表的测试用索引，58/58 个探测值都被检测出泄露。
- `tests/integration/test_pipeline.py`：`value_hints` 这一步写进了 trace，提示块进入了提示词。
- 全量测试 865 项通过、1 项跳过（bird_mini，只在 CI 中运行）。

### 离线召回率（smoke 50，不调用 LLM，`scripts/value_hints_recall.py`）

口径见 Q3-3：gold SQL 中作为过滤值的字符串字面量（比较、IN、LIKE、POSITION），排除类型转换的脚手架和 ISO 日期。

| 指标 | 结果 |
|---|---|
| 有提示块的题 | 41/50 |
| 提示块长度（全部 50 题，含空块） | 平均 427 字符（约 107 token），中位数 370，P90 1,034，最长 1,237 |
| 每题进提示块的列数 | 平均 3.8 |
| gold 过滤值 | 63 个，其中 60 个能在索引中找到（等于或包含于某列的某个值） |
| 提示块中出现了该值 | **49/60** |
| 提示块中出现了该值所在的列 | 49/60 |
| 有可索引过滤值的题 | 34 题，其中 27 题全部命中，30 题至少命中一个 |

**没命中的 11 个值**都不是靠取值匹配能找到的：
- **单字母代码**：`F`、`M`、`C`、`D` 是单字母代码，evidence 已经写明；
- **化学元素符号**：`cl`、`c` 只有 1–2 个字符，低于候选词的长度下限；
- **题中没有出现的取值**：编码 52、54 是题意推出来的取值，题中没有出现；
- **日期的组成部分**：两个月份数字。

**重点题**：

| 题 | 结果 |
|---|---|
| 40（编码的前导零） | gold 按数值比较 cdscode，没有可统计的字符串字面量。提示块的前 3 行就是三张表中的 `'04615150435602'`，题中写的是 4615150435602 |
| 144（"城市, 国家"） | 命中 `users.location`，列出 `'India' (206 rows)`，并注明 "india" 命中 74 个值。但前 3 个示例值被 'Location'、'Indiana' 占去，`'Bangalore, India'` 这种写法本身没有列出来 |
| 454（多值列） | 命中两张表的 diagnosis 列，列出 `'SLE'`、`'SLE, SjS'`、`'JRA->SLE'` |
| 校准第 4 题（漏了 `rtype = 'S'`） | **提示不了**：题中没有能对应到 `'S'` 的词。提示块 8 列全是 "school""street""seventh" 的噪声。这是 A+V 可能带偏模型的典型情况，要在 smoke 中看"原来对、现在错"的题 |

### 下一步

DeepSeek 开发 smoke（A 和 A+V，思考 off，各约 $0.03，`--budget-usd 0.05`），等你看完校准报告再跑（S3-4）：

```
python eval/run_bird.py --mode pipeline --config A-ds --subset smoke --provider deepseek --thinking off --budget-usd 0.05
python eval/run_bird.py --mode pipeline --config AV-ds --subset smoke --provider deepseek --thinking off --value-hints --budget-usd 0.05 --compare-to <A-ds 的 eval_run_id>
```

## 决策日志

| # | 日期 | 决策 |
|---|---|---|
| S3-1 | 2026-12-07 | 校准方案确认：官方提示词 + deepseek-flash + 思考 high，全量 500，`--budget-usd 1.55`，只在低谷时段（`--offpeak-only`）。开发 smoke 用 DeepSeek 思考 off。Gemini 按 $16.16 方案 |
| S3-2 | 2026-12-07 | 校准加检查点：跑到第 100 题时，ex_official < 35%，或 guard 拦截 + 执行错误 + 提取失败合计 > 20%，就停止并报告原因；否则跑完 |
| S3-3 | 2026-12-07 | Olist 列值索引采用方案 (b)：只索引未启用 RLS 的表（从 `pg_class.relrowsecurity` 读取），建索引账号为超级用户、BYPASSRLS 或表的属主时拒绝（value_hints_design §3.2） |
| S3-4 | 2026-12-07 | A+V 的 DeepSeek 开发 smoke 等你看完校准报告再跑 |
