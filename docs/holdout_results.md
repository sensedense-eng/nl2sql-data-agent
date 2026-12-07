# holdout 450 题结果：A 与 A + D-err（T11，S3-16）

日期：2026-12-07（运行），2026-12-08（报告）。代码 `7a958af`（stage-3，工作区干净）。
所有数字来自 `meta.eval_run` / `meta.eval_item`，由 `scripts/bird_counterfactual.py` 生成（JSON 存在 `eval/bird/reports/holdout_counterfactual_*.json`），复现命令见文末。只记题号和数字，不含 BIRD 题目文本（S2-5）。

## 1. 头条

| 模型 / 思考 | 运行 | A | A + D-err | 修复增益 | McNemar p |
|---|---|---:|---:|---:|---:|
| **gemini-4-hydrogen / low** | 1 次 | **358/450 = 79.56%**（95% 区间 75.59–83.02） | **360/450 = 80.00%**（76.06–83.43） | +2（417、449） | 0.5 |
| deepseek-flash / off | r1 | 239/450 = 53.11%（48.49–57.68） | 247/450 = 54.89%（50.27–59.43） | +8 | 0.0078 |
| deepseek-flash / off | r2 | 236/450 = 52.44%（47.83–57.02） | 241/450 = 53.56%（48.94–58.11） | +5 | 0.0625 |
| deepseek-flash / off | r3 | 244/450 = 54.22%（49.60–58.77） | 250/450 = 55.56%（50.94–60.08） | +6 | 0.031 |
| deepseek-flash / off | **3 次均值（极差）** | **239.67 = 53.26%**（236–244） | **246 = 54.67%**（241–250） | **+6.33**（5–8） | — |

区间是 Wilson 95% 区间。

- **口径**（S3-16）：A 和 A + D-err 来自同一次 D-err 运行。修复只在第一次尝试失败（执行报错、超时、guard 可修复类拒绝）之后才触发，第一次尝试的提示词与配置 A 逐字相同，所以第一次尝试的结果就是 A 的结果：
  - A 判对 = 最终判对且没有修复；
  - A + D-err 判对 = 最终判对。

  两者之差恰好是被修复改对的题，不可能有题因修复变错。
- **McNemar p 的含义有限**：不一致题只有"修复改对"一个方向（b = 增益，c = 0），p 只说明"增益不是 0"。它不包含两次独立生成之间的随机波动。两个模型的 A 和 A + D-err 的 Wilson 区间都大幅重叠。
- **DeepSeek 3 次之间 A 的极差是 8 题**（236–244），大于每次的修复增益（5–8 题）。所以修复的效果只能在同一次运行内读出，不能拿不同运行的分数相减。
- **两个模型的差距**：hydrogen 比 DeepSeek（思考 off）高约 26 个百分点，远大于修复带来的差异。

### smoke 50 题（单列，不并入头条）

| 模型 | 运行 | A | A + D-err | 修复增益 |
|---|---|---:|---:|---:|
| hydrogen / low | `ec10b470`（`b814c47`） | 37/50 | 38/50 | +1（171） |
| DeepSeek / off | `d84d3f97`、`6daceca7`、`5d7d62c8` | 22、21、20 | 22、22、20 | 0、+1（221）、0 |

smoke 是开发集，每一项改进都在上面看过，所以只作参考（D20）。holdout 和 smoke 的运行分别在两个 commit 上跑，所以不合并成 500 题的分数。

## 2. 运行设置

| 项 | DeepSeek r1 / r2 / r3 | hydrogen |
|---|---|---|
| eval_run | `6062224b`、`aaf66c6d`、`8d6d4fd1` | `ec26eb1c` |
| config | `holdout-Derr-ds-r1/2/3` | `holdout-Derr-hy` |
| 子集 | `--subset holdout`：全部 500 题去掉 smoke 50 题，450 题、11 个库 | 同左 |
| 设置 | 思考 off，`--repair-on-error`，`--offpeak-only`，`--budget-usd 0.15` | 思考 low，`--repair-on-error`，`--budget-usd 8` |
| 时间（UTC，2026-12-07） | 14:50–15:02、15:02–15:14、15:14–15:26 | 15:26–16:10 |
| 状态 | 3 次都跑完 450 题，没有暂停；466、463、467 次调用全部在低谷时段 | 跑完 450 题，没有暂停，452 次调用 |

先跑 DeepSeek 3 次，再跑 hydrogen，四次不重叠，避免数据库负载增加超时。gold 执行失败 0 题，所以"全部"和"排除 gold 失败"两个口径相同。

## 3. 修复明细

### 3.1 汇总

| 运行 | 触发 | 其中报错 / guard 拒绝 | 修复调用 | 结果 | 修对 | 修复费用 | 占整次运行 |
|---|---:|---|---:|---|---:|---:|---:|
| DS r1 | 15 | 13 / 2 | 16 | 执行 16 | 8 | $0.003430 | 4.9% |
| DS r2 | 12 | 10 / 2 | 13 | 执行 12，原样返回 1 | 5 | $0.002575 | 4.2% |
| DS r3 | 15 | 14 / 1 | 17 | 执行 16，原样返回 1 | 6 | $0.003328 | 5.3% |
| hydrogen | 2 | 1 / 1 | 2 | 执行 2 | 2 | $0.013424 | 0.24% |

- 修复作废（意图校验不通过）**0 次**，LLM 出错 0 次，超时触发 0 次。
- DeepSeek 触发 12–15 题（2.7–3.3%），与 smoke 上的比例（1–2/50）和 +R 报告预计的"约 9–18 题"一致。hydrogen 只触发 2 题（0.4%），比按 smoke 推算的少。
- DeepSeek 触发的题，修对的比例是 8/15、5/12、6/15，合计 19/42（45%）。

### 3.2 DeepSeek 逐题（3 次）

"对"指修复后判对；"错"注明最终状态；"—"表示该次没有触发修复。错误类别是 `eval_item.detail.repair` 中记录的 `error_code_before`。

| 题 | 库 | 第一次失败的类别 | r1 | r2 | r3 |
|---|---|---|---|---|---|
| 4 | california_schools | undefined_object | — | — | 错（执行成功） |
| 6 | california_schools | undefined_object | 错（空结果） | 错（空结果） | 错（空结果） |
| 11 | california_schools | undefined_object | — | — | 错（修复 2 次仍报错） |
| 20 | california_schools | undefined_object | 对 | — | — |
| 24 | california_schools | undefined_object | — | 错（原样返回） | 错（原样返回） |
| 37 | california_schools | undefined_object | 错（空结果） | 错（空结果） | 错（空结果） |
| 42 | california_schools | undefined_object | 对（第 2 次修复） | 对（第 2 次修复） | 对（第 2 次修复） |
| 43 | california_schools | undefined_object | 错（执行成功） | 错（执行成功） | 错（执行成功） |
| 143 | codebase_community | datatype | 对 | — | — |
| 150 | debit_card_specializing | undefined_object | — | — | 错（执行成功） |
| 174 | european_football_2 | undefined_object | 错（执行成功） | — | — |
| 184 | european_football_2 | undefined_object | — | 错（执行成功） | — |
| 199 | financial | undefined_object | 错（执行成功） | — | — |
| 213 | financial | grouping | — | — | 错（执行成功） |
| 217 | financial | guard G08 | 错（执行成功） | 对 | 对 |
| 222 | financial | undefined_object | 对 | — | — |
| 230 | financial | guard G11 | 对 | 对 | — |
| 235 | financial | undefined_object | 对 | 错（执行成功） | 对 |
| 281 | formula_1 | undefined_object | — | 对 | 对 |
| 303 | student_club | other | 错（执行成功） | — | 错（执行成功） |
| 387 | thrombosis_prediction | undefined_object | 对 | 对 | 对 |
| 389 | thrombosis_prediction | undefined_object | 对 | 错（执行成功） | 对 |

- 3 次中都被修对的只有 42 和 387；10 道题至少被修对过一次（20、42、143、217、222、230、235、281、387、389）。
- 3 次合计触发 42 题次：修对 19；修复后能执行但答案不对 20（其中空结果 6）；仍报错 1；原样返回 2。也就是说，没修对的大多已经能执行：修复能消除报错，不保证语义正确。这一点与 smoke 上的观察相同。
- 6 和 37 在 3 次中都是修复后得到空结果。D-err 不处理空结果（`repair_on_empty` 关闭，S3-16），所以停在这里。
- 第一次失败的类别以 `undefined_object` 为主（r1 11/15、r2 10/12、r3 12/15）。

### 3.3 hydrogen

| 题 | 库 | 第一次失败 | 修复后 | 题的总时延 |
|---|---|---|---|---:|
| 417 | thrombosis_prediction | 执行报错（other） | 执行成功，判对 | 9.1 s |
| 449 | thrombosis_prediction | guard G08 拒绝 | 执行成功，判对 | 12.4 s |

449 在校准中也被 guard 拦下（`regexp_match`，S3-9 中保持拒绝）。这次由通用的修复机制改写后通过，guard 本身没有改动（S3-10）。

### 3.4 没有进入修复的失败

- guard 安全类拒绝：146（4 次运行都是 G08 且没有修复，按设计不修复）。
- 生成层不作答（`blocked`，`no_sql` 或 `cannot_answer`）：DS r1 的 294、492；r2、r3 的 492；hydrogen 的 314、324。D-err 不覆盖这一类。
- 最终仍报错：r2 的 24；r3 的 11、24（见上表）。

## 4. 按库和按难度

| 库 | n | DS r1 A → A+D-err | DS r2 | DS r3 | hydrogen |
|---|---:|---|---|---|---|
| california_schools | 44 | 15 → 17 | 16 → 17 | 16 → 17 | 25 → 25 |
| card_games | 62 | 39 → 39 | 38 → 38 | 40 → 40 | 53 → 53 |
| codebase_community | 28 | 5 → 6 | 6 → 6 | 6 → 6 | 22 → 22 |
| debit_card_specializing | 11 | 4 → 4 | 4 → 4 | 4 → 4 | 4 → 4 |
| european_football_2 | 28 | 19 → 19 | 16 → 16 | 17 → 17 | 25 → 25 |
| financial | 41 | 13 → 16 | 16 → 18 | 17 → 19 | 29 → 29 |
| formula_1 | 50 | 35 → 35 | 33 → 34 | 33 → 34 | 44 → 44 |
| student_club | 33 | 20 → 20 | 20 → 20 | 20 → 20 | 20 → 20 |
| superhero | 45 | 27 → 27 | 27 → 27 | 28 → 28 | 40 → 40 |
| thrombosis_prediction | 79 | 46 → 48 | 44 → 45 | 46 → 48 | 69 → 71 |
| toxicology | 29 | 16 → 16 | 16 → 16 | 17 → 17 | 27 → 27 |

| 难度 | n | DS r1 | DS r2 | DS r3 | hydrogen |
|---|---:|---|---|---|---|
| challenging | 415 | 222 → 230 | 219 → 224 | 227 → 233 | 335 → 337 |
| moderate | 28 | 13 → 13 | 13 → 13 | 13 → 13 | 18 → 18 |
| simple | 7 | 4 → 4 | 4 → 4 | 4 → 4 | 5 → 5 |

- 2026 修订版把 500 题中的 460 题标为 challenging（`src/data_agent/bird/subset.py`），所以按难度的分解在 holdout 上几乎没有信息量；moderate 和 simple 加起来只有 35 题。
- DeepSeek 的修复增益集中在 financial（+2 到 +3）、california_schools（+1 到 +2）和 thrombosis_prediction（+1 到 +2）。
- 两个模型差距最大的库是 codebase_community（DS 5–6/28，hydrogen 22/28）。这只是观察，没有做逐题分析（S3-10：holdout 的错题不用于设计改进）。

## 5. 费用、token 和时延

| 运行 | 费用 | 每题 | 调用 | 输入 token | 其中缓存命中 | 思考 token | 时延中位数 | p90 | 最大 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| DS r1 | $0.069379 | $0.000154 | 466 | 1,694,780 | 93.7% | 0 | 1.39 s | 2.31 s | 19.9 s |
| DS r2 | $0.061320 | $0.000136 | 463 | 1,685,917 | 94.7% | 0 | 1.37 s | 1.99 s | 10.5 s |
| DS r3 | $0.062322 | $0.000138 | 467 | 1,699,490 | 94.7% | 0 | 1.35 s | 2.08 s | 11.5 s |
| hydrogen | $5.666368 | $0.012592 | 452 | 1,829,330 | 0.6% | 320,859 | 4.59 s | 7.43 s | 126.8 s |

- **预算**：DeepSeek 每次上限 $0.15，实际 $0.061–0.069，3 次合计 $0.1930；hydrogen 上限 $8、估算约 $5.5，实际 $5.666（估算的 1.03 倍）。都没有超过估算的 1.5 倍。
- `eval_item.latency_ms` 包括 gold SQL 的执行时间（本次 gold 最长 2.5 s）。
- hydrogen 最慢的 3 题（17：126.8 s，41：101.4 s，164：59.7 s）都没有触发修复。单条 SQL 的超时是 30 秒，加上 gold 最长 2.5 秒，也远不到这个时长，所以多出来的时间来自模型调用这一侧（包括客户端可能的重试，日志中没有区分）。这与 +R 报告中"hydrogen 服务端时延波动大"的记录一致。
- 被修复的题：hydrogen 每题 9–12 s（中位数的 2–3 倍）；DeepSeek 每次修复调用 0.7–2.8 s。
- DeepSeek 修复沿用原对话前缀，缓存命中率仍在 94% 左右；hydrogen 的缓存命中几乎为 0，与 smoke 相同。

## 6. 与校准的关系（参考，不是对照）

校准运行 `f4405ee8`（官方提示词、DeepSeek 思考 high、S3-8 之前的 guard、全部 500 题）在同样这 450 题上是 287/450 = 63.78%（区间 59.24–68.08）。这比本次 DeepSeek（我们的提示词、思考 off）的 A 高约 10 个百分点。两者同时改变了提示词、思考设置和 guard 版本，所以**不能**把差距归因于其中任何一项。另外，校准跑过全部 500 题，holdout 的错题在那时出现过；按 S3-10，这些错题只用于修复与既有决策不一致的 bug（S3-9），本次的最终配置和修复机制都不是针对它们设计的。

## 7. 结论

- 最终配置 A + D-err 在 holdout 450 题上：**hydrogen 80.00%**（A 79.56%），**DeepSeek 3 次均值 54.67%**（A 53.26%）。
- D-err 是一个小而确定的正效应：它不会让题变错，在 DeepSeek 上每次多对 5–8 题（约 +1.1 到 +1.8 个百分点），在 hydrogen 上多对 2 题。模型越弱、第一次报错越多，修复的收益越大。
- 代价很小：修复费用占 DeepSeek 运行的 4–5%、hydrogen 的 0.24%；只有被修复的题变慢。
- 修复的上限受语义错误限制：DeepSeek 上触发的 42 题次中，20 次修复后能执行但答案仍不对，只有 3 次仍然失败。

## 复现

```powershell
.venv\Scripts\python.exe scripts\bird_counterfactual.py 6062224b-23c6-4c7d-9ce3-886cedd9e4d1 aaf66c6d-0c60-428e-b3cc-052cd6e489d6 8d6d4fd1-45aa-45ce-b16c-0cadcaac8392 --json eval\bird\reports\holdout_counterfactual_deepseek.json
```

```powershell
.venv\Scripts\python.exe scripts\bird_counterfactual.py ec26eb1c-2087-4886-84e7-ef6f8d1a5529 --json eval\bird\reports\holdout_counterfactual_hydrogen.json
```

smoke 部分：

```powershell
.venv\Scripts\python.exe scripts\bird_counterfactual.py d84d3f97-de00-414b-884c-b45e17aac565 6daceca7-274f-4237-9d5a-0c1f21fab2cc 5d7d62c8-f4f1-43fb-a87d-8282801d7b6d
```

```powershell
.venv\Scripts\python.exe scripts\bird_counterfactual.py ec10b470-7b81-4553-b562-81103ad461b4
```

运行命令（已在 `7a958af` 上执行，不要重跑）：

```powershell
.venv\Scripts\python.exe eval\run_bird.py --mode pipeline --config holdout-Derr-ds-r1 --subset holdout --provider deepseek --thinking off --offpeak-only --budget-usd 0.15 --repair-on-error
```

```powershell
.venv\Scripts\python.exe eval\run_bird.py --mode pipeline --config holdout-Derr-hy --subset holdout --provider gemini --thinking low --budget-usd 8 --repair-on-error
```
