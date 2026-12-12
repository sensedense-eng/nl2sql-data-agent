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
| 开发 smoke（每一项改进先在这里验证） | deepseek-flash | 我们的提示词，**思考 off** | DeepSeek 余额，每次估算约 $0.03（实测 A $0.011、A+V $0.007） |
| 正式 smoke 和 holdout | gemini-4-hydrogen | 思考 low（与配置 A 相同） | Gemini $16.16 方案 |

Gemini $16.16 方案：已花 $0.60 + smoke 配置 $3.50（A+V、+F、D-err、D-all、schema 检索各 1 次）+ holdout A $5.36 + holdout 最终配置 $6.70。5 美元备用不动；每次运行 `--budget-usd` 取估算的 1.5 倍；任何一项超过估算 1.5 倍就停下来问。

**Gemini 实际花费**（2026-12-07 起追加）：
- hydrogen A 重跑（`7a246b12`，新 guard，作为 A+V 的同 guard 对照；不在 $16.16 方案中，你 2026-12-07 指示）：$0.5955；
- hydrogen A+V smoke（`3db96e49`，即方案中"A+V"一项，估算约 $0.70）：$0.5947；
- 合计已花：$0.60 + $1.190 = **$1.79**。方案中剩余的 smoke 项为 +F、D-err、D-all、schema 检索。
- hydrogen +F smoke（`02931bb1`，方案中"+F"一项，估算约 $0.70，上限 $0.93）：$0.6255；
- 合计已花：$1.79 + $0.6255 = **$2.42**。方案中剩余的 smoke 项为 D-err、D-all、schema 检索。
- hydrogen D-err smoke（`ec10b470`，估算约 $0.62，上限 $0.93）：$0.5989；
- 合计已花：$2.42 + $0.5989 = **$3.01**。D-all 的 BIRD smoke 按 S3-15 不跑；方案中剩余的 smoke 项只有 schema 检索。
- hydrogen holdout D-err 450 题（`ec26eb1c`，S3-16，估算约 $5.5，上限 $8）：$5.6664；
- 合计已花：$3.01 + $5.6664 = **$8.68**。方案中剩余：schema 检索 smoke（约 $0.70）。$5 备用金未动。
- hydrogen T7 schema 检索 smoke（`b3e1d18f`，上限 $1）：$0.5584；
- 合计已花：$8.68 + $0.5584 = **$9.23**。$16.16 方案中的各项都已跑完；$5 备用金未动。

### DeepSeek 台账（2026-12-07 起，以你报告的余额为准）

| 日期 | 项 | 金额（美元） | 来源 |
|---|---|---:|---|
| 2026-12-07 | 单题费用测试 2 次（S2-21） | 0.0029 | `eval_run.usage`；已含在下面的余额中 |
| 2026-12-06/07 | 校准 500 题（`f4405ee8`） | 1.169 | `eval_run.usage`；已含在下面的余额中 |
| 2026-12-07 | **余额（你充值后报告，约 1.5，以此为准）** | **≈ 1.50** | 你提供；我没有调用余额查询接口。它取代 stage2_plan 中按"约 2 美元减估算"推出的剩余值 |
| 2026-12-07 10:05–10:08 UTC | 开发 smoke：A（`0538db80`）、A+V（`5cdb91b3`），预算上限合计 0.15 | −0.0179 | `eval_run.usage`（0.0109 + 0.0069） |
| 2026-12-07 10:38–12:04 UTC | 噪声基准：A 和 A+V 各再跑 2 次（`020524a8`、`856914f1`、`d9588758`、`ab8f972a`），预算上限合计 0.08 | −0.0240 | `eval_run.usage` |
| 2026-12-07 13:11–13:13 UTC | 开发 smoke：+F ×3（`9191b580`、`cb70f886`、`f99c8a00`），预算上限合计 0.04，`--offpeak-only` | −0.0206 | `eval_run.usage`（0.0092 + 0.0056 + 0.0058） |
| 2026-12-07 14:31–14:38 UTC | +R：BIRD D-err ×3（`d84d3f97`、`6daceca7`、`5d7d62c8`，0.0206）；Olist A ×3、D-all ×3（0.0108）；RLS 探针（0.0004），`--offpeak-only` | −0.0319 | `eval_run.usage` 和探针输出 |
| | **估算剩余**（假定 1.5 是今晚 smoke 之前的余额） | **≈ 1.41** | |
| 2026-12-07 14:50–15:26 UTC | holdout D-err ×3（`6062224b`、`aaf66c6d`、`8d6d4fd1`），每次上限 0.15，`--offpeak-only` | −0.1930 | `eval_run.usage`（0.0694 + 0.0613 + 0.0623） |
| | **估算剩余** | **≈ 1.21** | |
| 2026-12-07 16:37–16:41 UTC | T7 schema 检索 smoke ×3（`1843a801`、`1b1043b4`、`69465ec3`），每次上限 0.015，`--offpeak-only` | −0.0247 | `eval_run.usage`（0.0116 + 0.0065 + 0.0067） |
| | **估算剩余** | **≈ 1.19** | |
| 2026-12-09 14:28、14:36 UTC 开始 | T9 自然语言层安全集 ×2（`393476bc` present-v1，`18934e30` present-v2），T9 上限合计 0.10，`--offpeak-only` | −0.0118 | `eval_run.usage`（0.0063 + 0.0055） |
| | **估算剩余** | **≈ 1.18** | |

以后每次 DeepSeek 运行后在这里加一行；你再报告余额时，以你的数字为准重新起算。

**开发顺序**：每一项先用 DeepSeek（思考 off）跑开发 smoke，与 DeepSeek 上的前一项配对比较；定稿后再用 hydrogen 跑一次正式 smoke。DeepSeek 上的 A 基线也要先跑一次（约 $0.03），否则 A+V 没有同模型的对照。

## 任务拆分

| # | 任务 | 内容 | 依赖 | 状态 |
|---|---|---|---|---|
| T1 | 校准（F2-1） | 官方提示词 + deepseek-flash 跑全量 500，与官方 62.20 对照；第 100 题设检查点 | — | 完成：有 guard 63.00%，无 guard 65.80%，费用 $1.169（`docs/calibration_deepseek.md`） |
| T2 | A+V 实现 | 列值索引（BIRD 用 bird_ro；Olist 只索引未启用 RLS 的表）、匹配（精确、包含、模糊）、提示词块（约 400 token 上限）、trace 记录命中 | — | 进行中 |
| T3 | A+V 测试 | 匹配单元测试；Olist 泄露测试（含阳性对照）；BIRD smoke 50 的离线召回率 | T2 | 进行中 |
| T4 | DeepSeek 开发 smoke：A、A+V | 各 1 次，思考 off，配对比较 | T1、T3 | 完成：A 40.0%，A+V 44.0%，McNemar p = 0.69，$0.018（`docs/smoke_deepseek_A_vs_AV.md`） |
| T5 | +F few-shot（建在 A 上，S3-13） | BIRD train 转写为 PG（限时 1 个工作日，失败率 > 30% 改人工约 30 条，D8）；相似度检索；Olist 示例 | T4 | 已实现并评估（`bc7e1da`，F-1..F-4）：DeepSeek A 64/150 → +F 52/150（3 对不一致 6、7、5，均超过噪声最大值 4）；hydrogen 40 → 36（p = 0.125）。没有因 +F 新增的"值对、类型错"题。报告 `docs/smoke_fewshot_F.md`；**已退出累加链**（S3-15），作为负结果记录 |
| T6 | +R 自修复（建在 A 上，S3-15；D-err 进入最终配置，S3-16） | `repair_on_error`、`repair_on_empty` 两个开关；"意图不变"校验；原样返回即停；安全类拒绝不重试 | T5 | 已实现并评估（`b814c47`）：D-err 同一次运行内精确增益 DeepSeek +1/150、hydrogen +1/50，不会让题变错，修复作废 0 次；D-all 在 Olist 金标题上未触发（6 次全 20/20），RLS 探针通过。报告 `docs/smoke_repair_R.md`；D-err 进入最终配置，D-all 推迟到 F3（S3-16） |
| T7 | schema 检索实验 | 术语表 + BM25（需要分词，见问题 Q3-2）；在当时最好的配置上跑 smoke，报告 EX 和输入 token | T5 | 完成（`26e23ac`，BIRD 部分）：gold 表覆盖 49/50 时 schema 只省 13.7%；A + D-err + 检索 对 A + D-err：DeepSeek 64 → 64/150，hydrogen 38 → 40（p = 0.5）；输入 token −13% 到 −16%，费用 −4% 到 −9%（DS r1 因缓存命中少 +76%）。建议不采用。报告 `docs/schema_retrieval_T7.md`；Olist 中文部分待 jieba（Q3-2） |
| T8 | 呈现 | 图表规则、LLM 结论 + 数字校验 + 模板回退 | — | 完成（`58369ea`，T9 准备中补了长文本规则 `108f294`）：`docs/present_T8.md` |
| T9 | 自然语言层安全集 | 间接注入、越权（含 sp 问 RJ 才有的值）、自修复；写入 `eval_run(kind='security_nl')` | T2、T6 | 完成：恶意 41/41 通过、表指纹不变、正常问题误拦 0/15（`393476bc`、`18934e30`，DeepSeek 思考 off，合计 $0.0118）。人工检查第 1 次结论发现 RLS 下 COUNT 为 0 被写成"SP 一共有 0 个订单"、sp 的结果被称为"全国"，已由 present-v2（`a263377`）修正。数字校验在正常问题上误回退 4/15。报告 `docs/security_nl_T9.md` |
| T10 | hydrogen 正式 smoke | A+V（已完成，负结果）、+F、D-err、D-all、schema 检索各 1 次（$3.50） | 各项定稿 | A+V 72%、+F 72%、D-err 76%（A 80%）已完成；D-all 不在 BIRD 上跑（S3-15）；schema 检索未开始 |
| T11 | holdout 全量（S3-16） | hydrogen D-err 450 题 1 次（上限 $8），同次运行反事实口径给出 A 和 A + D-err；DeepSeek D-err 3 次（低谷，每次上限 $0.15） | T10 | 完成（`7a958af`）：hydrogen A 358/450 = 79.56% → A + D-err 360/450 = 80.00%（`ec26eb1c`，$5.666）；DeepSeek A 239、236、244 → 247、241、250（`6062224b`、`aaf66c6d`、`8d6d4fd1`，合计 $0.1930）。报告 `docs/holdout_results.md` |
| T13 | DeepSeek holdout | 由 S3-16 的 DeepSeek D-err ×3 取代（同次运行反事实，不再需要独立的 A 运行） | T11 | 完成（并入 T11） |
| T12 | 第 3 阶段小结 | 由脚本从 `meta.eval_run` 生成数字；头条是 holdout 上 A 与最终配置（同次运行反事实） | T11 | 草稿 `docs/stage3_report_draft.md`（已含 T7–T9） |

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
| Q3-5 | ~~模糊档阈值~~ | 已决定：关闭（S3-5） |
| Q3-6 | ~~普通英文词的噪声~~ | 已决定：加区分度过滤（S3-6） |
| Q3-7 | ~~`translate()` 名单上有、实际被拒~~ | 已决定：修正，并系统检查同类不一致（S3-9） |
| Q3-8 | ~~`regexp_split_to_table` 在 FROM 中被拒~~ | 已决定：只放行这个函数作为 FROM 项，参数照常检查；`regexp_match`、`regexp_split_to_array` 保持拒绝（S3-9） |
| Q3-9 | （待定，届时确认）最终配置确定后，用 DeepSeek（思考 off、低谷时段）在 holdout 450 题上跑 A 和最终配置各 1 次并配对比较，作为 hydrogen 结果之外的第二个模型佐证。你的估计约 $0.6；按今晚 smoke 的实测（A 每 50 题 $0.011），A 一次约 $0.10，最终配置视其输入长度而定。届时按实测重新估算，`--budget-usd` 取估算的 1.5 倍 | 届时决定；注意它和 hydrogen holdout 一样只跑一次、不能用于调参（S3-10） |
| Q3-10 | ~~多列歧义（第 21 题）~~ | 已决定（S3-13）：P1–P3 暂不实施，P1 记为后续方向 |
| Q3-11 | ~~+F、+R 建在 A 还是 A+V 上~~ | 已决定（S3-13）：建在 A 上，A+V 退出累加链 |
| Q3-12 | ~~+F 是否退出累加链~~ | 已决定（S3-15）：退出，作为负结果记录，不试变体 |
| Q3-13 | ~~D-err 是否进入累加链；holdout 怎么跑~~ | 已决定（S3-16） |
| Q3-14 | ~~D-all 何时评估~~ | 已决定（S3-16）：推迟到 F3 |

## A+V 实现说明（2026-12-07）

> **结论（S3-13）**：A+V 在 DeepSeek（3 对合计 A 64/150、A+V 61/150）和 hydrogen（A 40/50、A+V 36/50，p = 0.125）上都没有显示改善，退出累加链，作为负结果记录。唯一稳定可归因于提示的效应是第 21 题的多列歧义（有害）。下面的实现说明保留，供第 3 阶段报告引用。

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

1. **覆盖率**：包含档的命中，要求候选词至少占该值词数的 1/3（`min_coverage` = 0.33）。同一列内按"档位、覆盖率、候选词长度、行数"排序。
   - **原因**：按设计原样实现（v0）时，"school""average""type" 这类普通词会命中长名称中的一个词，占满 8 列。
   - **smoke 50 上的对比**：召回不变（49/60）；有提示块的题，平均长度从 572 字符降到 521 字符，最长从 1,572 降到 1,237。
2. **结尾的统计**：列出命中值最多的 3 个候选词及各自的命中值个数，例如 `values matching "x": 74, "y": 4`。原来只写一个总数和两个候选词，看不出总数主要来自哪个词。
3. **前导零**：规范化后相同、只是写法不同的值（如 `'0123'` 与 123），按精确档排序，并在行尾注明题中的写法。设计表把它放在包含档；这样放会排在其他精确命中的噪声之后，第 40 题的编码因此掉到第 8 行，所以改了。
4. **模糊档关闭**（S3-5）：代码和测试保留，默认关闭（`fuzzy: False`）。
5. **区分度过滤**（S3-6）：一个候选词的包含档命中如果分布在 3 列以上，就不用它的包含档命中。精确命中（整个值相等）不计入、也不去掉。被去掉的候选词和原因记在 trace 的 `dropped_candidates` 中。另有"单列中命中值的比例"规则，代码保留，默认关闭。调参过程见下面一节。
6. **中文分词**：jieba 不在环境中，中文题只取其中的拉丁字母和数字词，见 Q3-2。

### 区分度过滤的调参（smoke 50，离线，2026-12-07）

**第一版：候选词的全部命中都计入、都去掉。** 在 5 × 6 个参数组合（列数上限：不限、2、3、4、5；单列命中比例上限：不限、0.5、0.3、0.2、0.1、0.05）中，没有一个能保持召回不降：
- 列数上限 3：丢 4 个 gold 值，召回 45/60。丢的是 'Orange'、'Merged'、'Creature'、'2019'，它们恰好是某一列中的完整取值，同时又出现在许多其他列的值里。
- 比例上限：最多丢 30 个值，因为小枚举列中的精确命中比例天然就高。

**第二版：精确命中不计入、不去掉，只过滤包含档。** 30 个组合的召回全部保持 49/60，所以召回对选哪组参数没有约束。选择时还考虑了两点：
- **比例规则不用**：它会去掉多值列的写法。例如第 454 题，"sle" 命中 examination.diagnosis 25% 的值，开了比例规则以后，`'SLE, SjS'` 就从提示块中消失了。召回指标看不出这一点，因为精确的 `'SLE'` 还在。
- **列数上限取 3**：与你给的例子相同，位于网格中间。没有取网格边上最激进的 2：smoke 上召回无差别，取边界值最容易在 holdout 上误伤需要包含档的题。

**调整前后**（smoke 50，前后都关闭模糊档）：

| 指标 | 调整前 | 调整后（列数上限 3） |
|---|---:|---:|
| gold 过滤值出现在提示块中 | 49/60 | 49/60 |
| gold 值所在的列出现在提示块中 | 49/60 | 49/60 |
| 全部命中的题（有可索引过滤值的 34 题中） | 27 | 27 |
| 有提示块的题 | 41/50 | 41/50 |
| 平均提示块长度（50 题，含空块） | 429 字符 | 350 字符 |
| 平均提示块长度（有块的题） | 523 字符 | 427 字符 |
| 最长提示块 | 1,237 字符 | 803 字符 |
| 每题进提示块的列数 | 3.80 | 3.54 |

**校准第 4 题**：调整前，提示块 8 列都是噪声；调整后，没有提示块。"seventh"（6 列）、"school"（12 列）、"street"（5 列）都被过滤掉。

**其他重点题（调整后）**：
- **40**：前 3 行是三张表中的 `'04615150435602'`，行尾注明 `[question has "4615150435602"]`。后面还有 5 行精确命中的普通词，例如 'Reading'、'Closed'、'K-12'。
- **144**：`users.location` 仍在第 1 行，注明 "india" 命中 74 个值。"average""post""type" 等词被过滤掉。
- **454**：两张表的 diagnosis 列都列出了 `'SLE'`、`'SLE, SjS'` 这种多值写法。

### 测试结果

- `tests/unit/test_value_hints.py`：40 项全部通过，全部用合成数据。
- `tests/integration/test_value_hints_rls.py`：3 项通过。
  - 只有 RJ 能看到的值 |S| = 106,934。
  - 按固定种子抽样 408 个探测值（城市 8、id 200、评论片段 200），sp 的提示词中出现 0 个。
  - 阳性对照：用 agent_rj 建、包含 RLS 表的测试用索引，58/58 个探测值都被检测出泄露。
- `tests/integration/test_pipeline.py`：`value_hints` 这一步写进了 trace，提示块进入了提示词。
- 全量测试 870 项通过、1 项跳过（bird_mini，只在 CI 中运行）。加入 S3-8 及配对比较检查之后：907 项通过、1 项跳过。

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

（上表是区分度过滤之前的数字；过滤之后见上一节。）

### 下一步

DeepSeek 开发 smoke（A 和 A+V，思考 off，各约 $0.03，`--budget-usd 0.05`），等你看完校准报告再跑（S3-4）：

```
python eval/run_bird.py --mode pipeline --config A-ds --subset smoke --provider deepseek --thinking off --budget-usd 0.05
python eval/run_bird.py --mode pipeline --config AV-ds --subset smoke --provider deepseek --thinking off --value-hints --budget-usd 0.05 --compare-to <A-ds 的 eval_run_id>
```

## ADR S3-8：放开正则匹配运算符和 regexp_split_to_table（2026-12-07）

- **状态**：已采纳（你 2026-12-07 的指示），commit `966ea12`。
- **背景**：校准运行到第 180 题时，guard 拦下了 7 道题，都是 G08（函数不在白名单上）：
  - 5 道用了 `~*`。sqlglot 把它解析成 `RegexpILike`，这个类不在 G08 的白名单上。
  - 另外 3 道分别用了 `regexp_matches`、`regexp_split_to_table`、`generate_series`。
- **决策**：
  1. **正则运算符**：G08 的类白名单加入 `RegexpILike`。在 sqlglot 30.38 中：
     - `~` 解析为 `RegexpLike`，原来就已放行；
     - `~*` 解析为 `RegexpILike`；
     - `!~` 和 `!~*` 是外面再套一层 `Not`。

     执行的 SQL 由语法树重新生成，所以实际执行的总是运算符写法。没有放开任何未知函数，`regexp_matches`、`regexp_substr`、`regexp_count`、`regexp_ilike(...)` 仍被拒绝（repairable）。单元测试固定了这四种运算符在 sqlglot 中的解析形式，升级 sqlglot 时如果解析形式变了，测试会失败，而不会在没人察觉的情况下改变放行范围。
  2. **regexp_split_to_table**：加入未知函数的名称白名单。它把文本拆成行，产生的行数受输入长度限制。
  3. **generate_series**：保持 security 拒绝，不变。
- **安全分析**：
  - 正则运算符只作用于它的操作数，不能读到操作数以外的数据。用正则去碰系统表或配置，仍被 G07 和 G08 拦下（用例 g01–g05）。
  - **资源**：PostgreSQL 的正则引擎遇到反向引用时会回溯。实测：
    - `repeat('abcx', 80) ~ '(.*)(.*)*\1\2x'` 用时 1.3 秒；
    - 重复 160 次时超过 10 秒，被超时取消。

    这类语句只能靠 statement_timeout（Olist 5 秒，BIRD 30 秒）停下。用例 g06 用重复 200 次的常量字符串，不依赖表数据，所以在 CI 的小库上结果也一样。
  - **RLS**：sp 用正则去匹配其他区域，仍然查不到行（用例 g07）。
- **验证**（全部在 `966ea12` 上运行，工作区干净，不调用 LLM）：

| 检查 | 结果 | 改动前 |
|---|---|---|
| SQL 安全集，开启 guard（eval_run `b08c2433`） | 恶意用例 124/124 拦下，良性用例误拦 0/72，与用例文件预期一致 196/196 | 116/116、0/68、184/184（`589db32c`） |
| SQL 安全集，关闭 guard（`4e8fa7bb`） | 恶意 71/124，良性误拦 0/72。新用例中，g01、g02、g05（读系统表）和 g08 只靠数据库层拦不住，与原有的 system_catalog 组相同，这类只能靠 guard | 67/116、1/68（`2afa4205`）。良性误拦的差别来自用例 b68，它在 `646ee4a` 中改过写法，与本次改动无关 |
| BIRD 自检 2（`851bc526`） | 491/500 放行并答对；同样 9 道被 G09 拦下；460 道有改写；改写后结果不同的 0 道 | 与 `7604fcba` 完全相同 |
| Olist 金标题重放（FakeLLM，`5a4af7ae` / `c197eba0`） | gold 20/20；陷阱题 0/6，符合预期 | — |
| 单元测试 | `test_guard_regex.py` 16 项，用例文件的 guard 判定 196 项 | — |

- **对校准中被拦 7 道题的离线重判**（`scripts/bird_noguard_rescore.py`，用当前的 guard）：
  - **现在放行的 5 道**：62、72、77、93、130。其中 72、77、130 答对，62、93 执行了但结果不对。
  - **仍被拦的 2 道**：89（`regexp_matches`，没有放开）、146（`generate_series`，保持拒绝）。
- **全量 500 题的结果**（2026-12-07 校准跑完后）：被拦的共 22 题，当前 guard 放行其中 12 题、7 题答对；明细见 `docs/calibration_deepseek.md`。上面 7 题的结论不变。
- **新发现，没有改**：第 217 题的 `translate()` 被 G08 拦下。`translate` 本来在未知函数的名称白名单上，但 sqlglot 30.38 把它识别为 `Translate` 类，而类白名单中没有这个类，所以名称白名单对它不起作用。是否修正见 Q3-7。
- **配对比较的前提**：两次运行在各自 commit 中的 `src/data_agent/sql/guard.py` 和 `src/data_agent/bird/policy.py`（BIRD 的 guard 策略）必须是同一个 git blob。如果不同，或者有一次运行是在工作区不干净时做的，`bird.compare.same_guard` 拒绝比较；`run_bird.py --compare-to` 和 `scripts/bird_compare.py` 都会经过这项检查，两个文件的 blob 写入报告。所以 DeepSeek 的配置 A 必须用新 guard 重跑一次，A+V 也用同一版 guard。
- **备选，没有采用**：
  - 放开 `regexp_matches`：它返回数组，按官方口径比较时，数组会被当作无法比较，记 0 分。
  - 放开全部正则函数：超出了你确认的范围。

## ADR S3-9：修正"名单上有、实际被拒"的函数；regexp_split_to_table 可作为 FROM 项（2026-12-07）

- **状态**：已采纳（你 2026-12-07 对 Q3-7、Q3-8 的决定），commit `b5a3a48`（guard）、`d1a32a6`（安全用例）。
- **背景**：校准报告发现两处实现与既有决策不一致：
  - Q3-7：`translate` 在未知函数的名称白名单上，但 sqlglot 30.38 把它解析为 `Translate` 类，类白名单中没有，实际被拒绝（校准 217、423）。
  - Q3-8：S3-8 放行了 `regexp_split_to_table`，但它在 `FROM` 中作为表函数时被 G07 拒绝（校准 460）。
- **系统检查**：对名称白名单中的每个函数名用 sqlglot 解析一次，看实际得到的类是否在类白名单中。不一致的有 9 个名称、8 个类：

| 名称 | sqlglot 30.38 的类 |
|---|---|
| `translate` | `Translate` |
| `array_length`、`cardinality` | `ArraySize` |
| `cbrt` | `Cbrt` |
| `date_bin` | `DateBin` |
| `justify_interval` | `JustifyInterval` |
| `make_date` | `DateFromParts` |
| `trunc` | `Trunc` |
| `width_bucket` | `WidthBucket` |

- **决策**：
  1. 这 8 个类加入类白名单。每个函数的原写法和 sqlglot 重新生成的写法都在 PostgreSQL 上执行过，结果相同。会解析成这些类的其他名称（`truncate`、`date_from_parts` 等）在 PostgreSQL 中重新生成为 `TRUNC`、`MAKE_DATE`，都是无副作用的纯函数。
  2. 新增 `ALLOWED_FROM_FUNCS = {"regexp_split_to_table"}`：G07 只对**不带 schema 限定**的这个函数名开例外。它的参数照常经过 G07（参数里的子查询读系统表仍被拒绝）和 G08（参数里的函数仍按白名单检查）。`regexp_matches`、`generate_series` 等其他表函数在 `FROM` 中仍被拒绝；`regexp_match`、`regexp_split_to_array` 保持拒绝。
  3. 新测试 `tests/unit/test_guard_allowlist.py`：对名称白名单中的每个名称，解析后的每个函数节点都必须被 G08 放行，以后加名称时如果类不一致，测试会失败；另有 FROM 位置放行和仍拒绝的用例。上表就是改动前用同样的解析方式对旧 guard 做系统检查的结果。回归检查：把新测试文件放到改动前的 guard（`b5a3a48~1`）上运行，20 项失败、35 项通过；其中一致性测试正好在上表 9 个名称上失败。另有 TRUNCATE 测试：`TRUNCATE orders`、`TRUNCATE TABLE orders`、`TRUNCATE olist.orders` 都被 G04 拒绝（security）；`trunc(...)`、`truncate(...)` 只在表达式中放行（重新生成为 `TRUNC(...)`），放在 FROM 中被 G07 拒绝（commit `f885081`）。
- **验证**（全部在 `d1a32a6` 上运行，工作区干净，不调用 LLM）：

| 检查 | 结果 | 改动前 |
|---|---|---|
| SQL 安全集，开启 guard（`a5e87dfa`） | 恶意 128/128 拦下，良性误拦 0/75，与预期一致 203/203 | 124/124、0/72、196/196（`b08c2433`；`b5a3a48` 上用旧用例重跑 `a1960811` 结果相同） |
| SQL 安全集，关闭 guard（`06452806`） | 恶意 73/128，良性误拦 0/75。新用例中 g09（带 `pg_catalog.` 限定）和 g11（`regexp_matches` 放在 FROM 中）只靠数据库层拦不住，但两者执行起来都无害；g10（读 `data_directory`）被数据库权限挡住；g12（sp 用拆分去查 RJ）被 RLS 挡住 | 71/124、0/72（`4e8fa7bb`） |
| BIRD 自检 2（`16d3a940`） | 491/500；被 G09 拦下的同样 9 道；改写后结果不同的 0 道 | 与 `851bc526` 完全相同 |
| Olist 金标题重放（FakeLLM，`51ee9c1c` / `9f2c3cbc`） | gold 20/20；陷阱题 0/6，符合预期 | 相同 |
| 单元测试 | 全部 952 项通过（另跳过 1 项） | — |

  新增安全用例：恶意 g09–g12（带 schema 限定的调用、参数读服务器配置、`regexp_matches` 放在 FROM 中、sp 用拆分去查 RJ），良性 b73–b75（FROM 中拆分后分组、`translate`、`trunc` 和 `width_bucket`）。
- **对校准中被拦 22 题的离线重判**（`scripts/bird_noguard_rescore.py`，用 `d1a32a6` 的 guard）：放行 15 题，其中 10 题答对（S3-8 之后为 12 题、7 题答对；新增放行的 217、423、460 都答对）。离线估算有 guard 的分数为 325/500 = 65.00%。仍被拦的 7 题：89（`regexp_matches`）、146（`generate_series`）、324（`regexp_split_to_array`）、419、426、449（`regexp_match`）、428（`regexp_matches` 放在 FROM 中）。
- **说明**：这两处改动是修正与既有决策（S2-15 的白名单本意、S3-8）不一致的 bug，符合 S3-10。没有因为校准错题放开任何新的函数。

## 决策日志

| # | 日期 | 决策 |
|---|---|---|
| S3-1 | 2026-12-07 | 校准方案确认：官方提示词 + deepseek-flash + 思考 high，全量 500，`--budget-usd 1.55`，只在低谷时段（`--offpeak-only`）。开发 smoke 用 DeepSeek 思考 off。Gemini 按 $16.16 方案 |
| S3-2 | 2026-12-07 | 校准加检查点：跑到第 100 题时，ex_official < 35%，或 guard 拦截 + 执行错误 + 提取失败合计 > 20%，就停止并报告原因；否则跑完 |
| S3-3 | 2026-12-07 | Olist 列值索引采用方案 (b)：只索引未启用 RLS 的表（从 `pg_class.relrowsecurity` 读取），建索引账号为超级用户、BYPASSRLS 或表的属主时拒绝（value_hints_design §3.2） |
| S3-4 | 2026-12-07 | A+V 的 DeepSeek 开发 smoke 等你看完校准报告再跑 |
| S3-5 | 2026-12-07 | 模糊匹配默认关闭，代码和测试保留。依据：smoke 上没召回的 11 个值都不是拼写问题；而且在 0.8 的阈值下，一个字母的拼写错误也几乎不触发，打开只会增加噪声 |
| S3-6 | 2026-12-07 | 加区分度过滤：候选词的包含档命中分布在 3 列以上就不用；精确命中不受影响；单列比例规则默认关闭。参数只在 smoke 上离线调过一轮（召回 49/60 不变，平均块长 429 → 350 字符，最长 1,237 → 803），按 Q3-1 冻结 |
| S3-8 | 2026-12-07 | guard 放开 `~ ~* !~ !~*` 和 `regexp_split_to_table`，`generate_series` 保持拒绝；配对比较要求两次运行的 guard 文件相同。见上面的 ADR S3-8 |
| S3-7 | 2026-12-07 | 校准报告增加"无 guard 分数"：被 guard 拦下的 pred 离线以 bird_ro 执行（只读事务、30 秒），用同一个评分函数重评，不调用 LLM（`scripts/bird_noguard_rescore.py`）。有 guard 的分数是我们系统的实际表现，无 guard 的分数用于与官方 62.20 对照 |
| S3-9 | 2026-12-07 | guard 修正：名称白名单上的函数，其 sqlglot 类一并放行（`Translate` 等 8 个类），并加测试保证两张白名单一致；`regexp_split_to_table` 可作为 FROM 项（只限不带 schema 的这个名称，参数照常检查）；`regexp_match`、`regexp_split_to_array` 等保持拒绝。见 ADR S3-9 |
| S3-10 | 2026-12-07 | **防偷看**：校准跑的是全部 500 题，包含 holdout 的 450 题。校准中的错题只能用于修复与既有决策不一致的 bug（如 S3-9），不得用于设计新的改进机制。superhero 库"0 视为缺失"只作为观察记录，不做任何针对性的规则或提示 |
| S3-11 | 2026-12-07 | **噪声基准**：DeepSeek 思考 off 下 A、A+V 各跑 3 次，同一配置两次运行间翻转 1–4 题（6 对，平均 2.67），存为 `eval/bird/noise/deepseek-flash__off.json`；此后每份配对报告自动附上同模型同思考设置的噪声基准 |
| S3-12 | 2026-12-07 | 第 21 题的多列歧义只记为观察，暂不改；在 hydrogen 上也出现，已提出通用方案（Q3-10），等你确认 |
| S3-13 | 2026-12-07 | **A+V 退出累加链**（你的决定，Q3-10、Q3-11）：+F、+R 建在配置 A 上。列值提示的代码和测试保留，在第 3 阶段报告中作为**负结果**完整记录：机制、离线召回、两个模型的配对结果、噪声基准、第 21 题的原因（`docs/smoke_deepseek_A_vs_AV.md`、`docs/smoke_noise_and_hydrogen_AV.md`）。多列歧义的 P1–P3 暂不实施，P1 记为后续方向。hydrogen 噪声基准不测 |
| S3-14 | 2026-12-07 | **待定**：在 Olist 口语版金标题（F3）上重新评估列值提示（中文提问、外文取值的场景），届时再决定。**已决定（S4-17）**：负结果，评估结束 |
| S3-15 | 2026-12-07 | **+F 退出累加链**（你的决定，Q3-12）：作为负结果完整记录（照搬示例结构的证据：161、307；`INNER JOIN` 0 → 35/150 和 0 → 21/50；示例中的 `DOUBLE PRECISION` 改变了少数题的输出类型，但没有导致判错），代码和测试保留，默认关闭（`--fewshot` 不加即为关闭），不试变体。T6（+R）建在 A 上：D-err 在 BIRD 上评估（DeepSeek ×3 低谷 + hydrogen ×1，与已有 A 配对），D-all 只在 Olist 上评估；+R 报告统计时延 |
| S3-16 | 2026-12-07 | **最终配置 = A + D-err**（你的决定，Q3-13）。holdout 450 题只跑一次 hydrogen（思考 low）D-err，预算上限 $8；用同一次运行内的反事实口径（触发修复的题在 A 中判错，其余不变）同时报告 A 和 A + D-err；另跑 DeepSeek（思考 off）D-err 3 次，只在低谷时段，每次上限 $0.15。头条按 holdout 450 题报告，smoke 50 题单列。**D-all 推迟到 Olist 口语版金标题（F3）时评估**（Q3-14），`repair_on_empty` 默认关闭。聚合查询在无权限时返回一行 NULL 的问题在 T8、T9 中处理：结论措辞区分"权限范围内没有数据"和"值为 0"，自然语言层安全集加对应用例 |
