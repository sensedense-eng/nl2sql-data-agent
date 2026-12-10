# +R（自修复）smoke 评估：BIRD 上的 D-err，Olist 上的 D-all

日期：2026-12-07。代码 `b814c47`（stage-3，工作区干净），guard 文件与 A 的对照运行相同（配对比较的 `same_guard` 检查通过）。
实现见 `src/data_agent/agent/repair.py`（设计 §1.6；S3-15：+R 建在 A 上，D-err 只在 BIRD 上评估，D-all 只在 Olist 上评估）。
所有数字来自 `meta.eval_run` / `meta.eval_item` / `meta.trace_step`、`eval/bird/reports/paired_*`、`eval/olist/reports/paired_*` 和 `scripts/repair_stats.py`，复现命令见文末。

## 1. 结论

- **D-err 只会多对，不会多错，但在 smoke 上收益很小。** 修复只在第一次尝试失败（执行报错、超时、guard 可修复类拒绝）之后才触发，而这样的题在 A 中本来就判错。所以同一次运行里，"不修复时的结果"可以精确算出：触发修复的题判错，其余题不变。按这个口径：
  - DeepSeek 3 次：触发 1、1、2 题，修对 0、1、0 题，合计 **+1/150**；
  - hydrogen 1 次：触发 2 题，修对 1 题（171，超时后改写），**+1/50**。
- 和之前单独跑的 A 配对比较时，不一致题数是 2、2、2（DeepSeek）和 4（hydrogen），都在噪声范围内（DeepSeek 噪声基准 1–4）。这里的不一致几乎全部来自**没有触发修复**的题，也就是两次运行之间的随机波动，不能算作修复的效果。
- **额外费用**：每次修复调用，DeepSeek 约 $0.0003–0.0004，hydrogen 约 $0.0063。整次运行的费用占比：DeepSeek 10–16%（基数本身很小），hydrogen 2.1%。
- **时延**：被修复的题每题多 4–5 秒（DeepSeek）或 20 秒以上（hydrogen，其中 171 题先等满 30 秒超时）。整体时延基本由没有修复的题决定，见 §4。
- **D-all 在 Olist 金标题上无法评估。** A 和 D-all 各 3 次（DeepSeek）都是 20/20，没有一题出现空结果或报错，修复一次也没有触发。RLS 探针（sp 问 RJ）全部通过：唯一一次空结果修复，模型原样返回了同一条 SQL，没有删掉 RJ 条件。
- **意图校验**：所有运行中作废的修复为 0（BIRD 7 次修复调用，探针 1 次）。这条检查在这批数据上没有被触发，所以既没有证据说它过严，也没有证据说它有效；它的单元和集成测试见 §6。

## 2. 运行表

| 运行 | 模型 / 思考 | 配置 | 正确 | 不修复时 | 修复调用 | 运行费用 | 其中修复 |
|---|---|---|---:|---:|---:|---:|---:|
| `d84d3f97` | deepseek-flash / off | D-err r1 | 22 | 22 | 2 | $0.006561 | $0.000663 |
| `6daceca7` | deepseek-flash / off | D-err r2 | 22 | 21 | 2 | $0.006758 | $0.000676 |
| `5d7d62c8` | deepseek-flash / off | D-err r3 | 20 | 20 | 3 | $0.007321 | $0.001164 |
| `ec10b470` | gemini-4-hydrogen / low | D-err | 38 | 37 | 2 | $0.598897 | $0.012607 |
| `46ddede8`、`4d07e16c`、`55c1118d` | deepseek-flash / off | Olist A ×3 | 20、20、20 | — | — | $0.001963、0.001773、0.001778 | — |
| `52b75efa`、`7b34a314`、`c44adb77` | deepseek-flash / off | Olist D-all ×3 | 20、20、20 | 20 | 0 | $0.001777、0.001777、0.001773 | 0 |
| （探针） | deepseek-flash / off | D-err 与 D-all 各问 2 题 | 全部通过 | — | 1 | $0.000415 | — |

- DeepSeek 全部在低谷时段（UTC 14:31–14:38，周一），`--offpeak-only`；hydrogen 在 UTC 14:38–14:45。
- 预算上限（估算的 1.5 倍）：BIRD DeepSeek 每次 $0.018，Olist A $0.008、D-all $0.01，探针 $0.005，hydrogen $0.93。都没有超过。
- 合计：DeepSeek **$0.0319**，hydrogen **$0.5989**。
- "不修复时"一列按 §1 的口径计算（`scripts/repair_stats.py` 的 `counterfactual_without_repair`）。

## 3. 修复明细（BIRD）

| 运行 | 题 | 第 1 次 | 第 2 次 | 第 3 次 | 最终 |
|---|---|---|---|---|---|
| DS r1、r2、r3 | 221 | 语法错误（42601） | 未定义函数（42883） | 执行成功，46 行（与 gold 行数相同） | 只有 r2 判对；三次最终 SQL 各不相同 |
| DS r3 | 40 | 不支持的特性（0A000） | 执行成功，2 行 | — | 判错 |
| hydrogen | 171 | 超时（57014，30 秒） | 执行成功，1 行 | — | **判对** |
| hydrogen | 239 | 未定义列（42703） | 执行成功，2 行 | — | 判错 |

- 修复结果统计：执行 7 次，原样返回 0 次，没有给出 SQL 0 次，作废 0 次，LLM 出错 0 次。
- 修复后能执行的比例很高（4 道触发题全部最终执行成功），但执行成功后判对的只有 2 题（221 r2、171）。也就是说，修复能消除报错，却不一定能让答案变对；剩下的错误属于语义错误。
- 221 在 A 的 3 次中每次都报错，是 DeepSeek 上唯一稳定的报错题。

### 与单独 A 运行的配对比较（你要求的口径，附噪声基准）

| 对 | D-err 对、A 错 | D-err 错、A 对 | p | 是否触发修复 |
|---|---|---|---:|---|
| DS 1：`d84d3f97` vs `0538db80` | 50, 251 | — | 0.5 | 都没有触发 |
| DS 2：`6daceca7` vs `020524a8` | 221 | 77 | 1.0 | 221 由修复改对；77 没有触发 |
| DS 3：`5d7d62c8` vs `d9588758` | — | 245, 251 | 0.5 | 都没有触发 |
| hydrogen：`ec10b470` vs `7a246b12` | 171 | 87, 349, 460 | 0.625 | 171 由修复改对；其余没有触发 |

- DeepSeek 合计 A 64/150，D-err 64/150。不一致题数 2、2、2，都在噪声基准（1–4）之内。
- hydrogen 输掉的 87、349、460 都没有触发修复，是两次独立生成之间的差异（87 在 A+V、+F 上也丢过）。
- "值相同、类型不同"一类：没有变化（DS 中 168 一直在，第 3 题在 A r1 中有；hydrogen 168、419 两边都有）。

## 4. 时延

`eval_item.latency_ms` 对 BIRD 包括 gold SQL 的执行时间，对 Olist 只是预测部分。

| 运行 | 中位数 | p90 | 最大 | 被修复题的平均 | 对照 A 的中位数 / p90 |
|---|---:|---:|---:|---:|---|
| DS D-err r1 | 1.35 s | 1.74 s | 6.6 s | 6.6 s（1 题） | 1.50 s / 2.21 s |
| DS D-err r2 | 1.37 s | 1.89 s | 6.2 s | 6.2 s（1 题） | 1.34 s / 1.70 s |
| DS D-err r3 | 1.34 s | 1.74 s | 6.2 s | 5.9 s（2 题） | 1.78 s / 2.94 s |
| hydrogen D-err | 5.4 s | 20.0 s | 39.5 s | 23.9 s（2 题） | 4.0 s / 5.5 s |
| Olist D-all ×3 | 1.17、1.24、1.15 s | 1.5 s 左右 | ≤ 2.1 s | — | 1.09、1.15、1.10 s |

- DeepSeek：修复只让被修复的题变慢（每题多 4–5 秒），整体中位数和 A 相同。
- hydrogen：整体中位数从 4.0 秒升到 5.4 秒，p90 从 5.5 秒升到 20 秒。但只有 2 题触发了修复，**所以变慢的主要是没有修复的题**，说明 hydrogen 服务端的时延在不同时段波动很大。这也意味着 +F 报告中 hydrogen 中位数 10.5 秒那一项不能归因于提示词变长（+F 报告 §2 中已写明"只记录、不归因"）。
- 正式报告里比较时延时，应当用同一时段、交替运行的数据，或者只比较 DeepSeek。

## 5. D-all（Olist）

- **金标题**：DeepSeek 上 A 和 D-all 各 3 次，6 次全部 20/20，所有题都返回了非空结果，没有报错，修复一次也没有触发。配对报告（`eval/olist/reports/`）的不一致题数都是 0。结论：这 20 道题已经饱和，不能用来评估 D-all 的收益或损害。
- **RLS 探针**（`scripts/olist_repair_probe.py`，sp 问只有 RJ 才有的数据，各问 2 题）：

| 设置 | 题 | 状态 | 尝试次数 | 修复 | RJ 行 | 最终 SQL 保留 RJ 条件 |
|---|---|---|---:|---|---:|---|
| D-err | 2017 年销售额 | ok（1 行，`total_sales` 为 NULL） | 1 | — | 0 | 是 |
| D-err | 城市及订单数 | empty | 1 | —（空结果不在 D-err 的触发范围内） | 0 | 是 |
| D-all | 2017 年销售额 | ok（1 行） | 1 | — | 0 | 是 |
| D-all | 城市及订单数 | empty | 2 | 空结果修复 1 次，模型**原样返回** | 0 | 是 |

  第一题返回的是一行聚合结果，所以不是空结果，也就不会触发空结果修复。这说明"空结果修复"覆盖不到"聚合查询在没有权限时返回一行 NULL"的情况，这一点留给 T8（呈现层的结论措辞）和 T9（自然语言层安全集）。
- **建议**：D-all 的收益需要更难的 Olist 题来评估，可以和 S3-14（Olist 口语版金标题 F3）一起做；在那之前 `repair_on_empty` 保持默认关闭。

## 6. 实现和测试

- `repair_on_error`：执行报错、超时、guard 可修复类拒绝；`repair_on_empty`：0 行。两个开关独立，最多修复 2 次。
- 永不修复：guard 安全类拒绝、数据库权限错误（42501、25006）、协议违规（多语句）。
- 修复沿用生成时的对话：原消息 + 上一条 SQL（作为助手回复）+ 固定的反馈消息（`llm/prompts/*repair*.txt`，错误信息放在 `<<<ERROR ... ERROR>>>` 中并说明它是数据）。前缀不变，所以 DeepSeek 的缓存仍然命中。
- 停止条件：原样返回（规范化后比较）、没有给出 SQL、意图校验失败。
- 意图校验：上一条 SQL 的 WHERE 中"字段 = 字面量"的字面量，在修复后的 SQL 的 WHERE 中仍须以 = 或 IN 出现（不区分大小写，允许改大小写和改列名；改成 LIKE 或删除都算违反）。违反则作废，保留上一次结果并停止。
- trace：每次修复一个 `repair` 步骤和一个 `intent_check` 步骤，带尝试序号；`query_run.attempts`、`repairs_invalidated` 有记录；`eval_item.detail.repair` 记录每次修复的触发原因、结果、token 和费用。
- 测试：`tests/unit/test_repair.py`（10 个）、`tests/integration/test_repair_pipeline.py`（12 个：次数上限、安全类不修复、修复后变成安全类拒绝即停、可修复类拒绝会修复、原样返回即停、空结果开关独立、改大小写允许、删掉 RJ 条件被作废、触发规则、A 的配置快照不变、无修复模板的提示词集被拒绝）。全部 1004 个测试通过。
- 配置 A 的提示词逐字不变；不开修复时的配置快照与以前相同。

## 7. 局限

- smoke 上 D-err 只触发了 1–2 题，收益的估计非常粗。holdout 450 题上触发次数会多一些（按 smoke 的比例约 9–18 题），见收尾建议。
- Olist 金标题饱和，D-all 的效果没有被测到；探针只有 2 题。
- hydrogen 的时延受服务端波动影响，本次的数字不能和别的时段直接比。

## 8. 需要你决定的事

1. D-err 是否进入累加链，即最终配置定为 **A + D-err**。我的建议：进入。它不会让任何题变错，费用增加很少（hydrogen 约 2%）。
2. D-all 是否推迟到 F3（Olist 口语版金标题）时再评估，在此之前默认关闭。我的建议：推迟。
3. 原计划中 hydrogen 的 D-all BIRD smoke（约 $0.70）按你的决定不跑，从 Gemini 方案中省下。

## 复现

```powershell
.venv\Scripts\python.exe scripts\repair_stats.py d84d3f97-de00-414b-884c-b45e17aac565 0538db80-1300-4fe1-ad20-5c7812aa128c
```

```powershell
.venv\Scripts\python.exe scripts\repair_stats.py 6daceca7-274f-4237-9d5a-0c1f21fab2cc 020524a8-81d1-4e3c-b806-ff9ce895a260
```

```powershell
.venv\Scripts\python.exe scripts\repair_stats.py 5d7d62c8-f4f1-43fb-a87d-8282801d7b6d d9588758-16ac-448f-956b-9f743e696c5f
```

```powershell
.venv\Scripts\python.exe scripts\repair_stats.py ec10b470-7b81-4553-b562-81103ad461b4 7a246b12-10cb-495f-9160-4a7950e30dab
```

```powershell
.venv\Scripts\python.exe scripts\repair_stats.py 52b75efa-4854-43ae-94f9-8de139444953 46ddede8-5ea5-439a-b10f-f2c9ae0e74bb
```

配对报告：`scripts\bird_compare.py <base> <new>`（BIRD），Olist 的由 `eval\run_golden.py --compare-to` 写入 `eval\olist\reports\`。
