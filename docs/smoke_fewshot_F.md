# +F（few-shot 示例）smoke 评估：DeepSeek ×3 与 hydrogen ×1

日期：2026-12-07。代码 `bc7e1da`（stage-3，工作区干净），guard 与 A 的对照运行相同（配对比较的 `same_guard` 检查通过）。
数据：BIRD mini-dev PostgreSQL smoke 50 题（与 A、A+V 相同的 50 题）。方案见 `docs/fewshot_plan.md`（F-1..F-4，已确认）。
所有数字来自 `meta.eval_run` / `meta.eval_item` 和 `eval/bird/reports/paired_*.md|json`，可用下文命令复现。

## 1. 结论（先说结果）

**按方案实现的 +F 在两个模型上都没有改善，反而变差。**

- DeepSeek（思考 off，3 次重复）：A 合计 64/150，+F 合计 52/150。3 对配对比较的不一致题数（5、7、5）都超过同模型噪声基准的最大值 4，且方向一致（+F 输的多）。
- hydrogen（思考 low，1 次）：A 40/50，+F 36/50，+F 只输不赢（4 题），p = 0.125。
- 单看任何一对都不显著（McNemar p 0.0625–0.69），但三对加 hydrogen 方向一致，所以不能把它当作噪声。
- **类型问题（你要求单列的"值相同、类型不同"）**：示例中的 `CAST AS REAL`（转写为 `DOUBLE PRECISION`）确实让模型在少数题上把输出改成了 float（第 60 题在 4 对中都由 Decimal 变为 float），但**没有因此新增任何一道"值对、类型错"的题**。+F 的损失不是类型造成的。

**决定（S3-15，2026-12-07）：+F 退出累加链，作为负结果记录；代码和测试保留，默认关闭；不试 §9 中的变体。** 负结果的三条证据：示例结构被照搬（161、307）；`INNER JOIN` 用量 0 → 35/150（DeepSeek）、0 → 21/50（hydrogen）；示例中的 `DOUBLE PRECISION` 改变了少数题的输出类型，但没有导致判错。

## 2. 运行表

| 运行 | 模型 / 思考 | 配置 | 正确 | 费用（美元） | 每题输入 token |
|---|---|---|---:|---:|---:|
| `0538db80` | deepseek-flash / off | A r1（已有） | 20 | 0.0109 | 3,530 |
| `020524a8` | deepseek-flash / off | A r2（已有） | 22 | 0.0061 | 3,530 |
| `d9588758` | deepseek-flash / off | A r3（已有） | 22 | 0.0061 | 3,530 |
| `9191b580` | deepseek-flash / off | +F r1 | 18 | 0.0092 | 3,887 |
| `cb70f886` | deepseek-flash / off | +F r2 | 17 | 0.0056 | 3,887 |
| `f99c8a00` | deepseek-flash / off | +F r3 | 17 | 0.0058 | 3,887 |
| `7a246b12` | gemini-4-hydrogen / low | A（已有，同 guard） | 40 | 0.5955 | 3,957 |
| `02931bb1` | gemini-4-hydrogen / low | +F | 36 | 0.6255 | 4,339 |

- DeepSeek 的 3 次 +F 都用 `--offpeak-only` 运行，记录时间为北京时间 21:11–21:13（UTC 13:11–13:13，周一，低谷时段）。r1 费用高于 r2、r3，A 的 r1 也是如此（0.0109 vs 0.0061），原因未查。
- 费用：DeepSeek +F 合计 **$0.0206**（上限 $0.04）；hydrogen +F **$0.6255**（上限 $0.93；方案中 +F 一项估算约 $0.70）。
- 输入 token：每题增加 DeepSeek +357（+10.1%）、hydrogen +382（+9.7%）。离线统计的示例块平均 1,336 字符，约 369 token，比方案估算的 300 略高。
- 输出：hydrogen 思考 token 34,907 vs 32,663（+6.9%），输出 token 7,036 vs 7,167。
- 时延：hydrogen +F 每题中位数 10.5 秒（A 为 4.0 秒），总时长约 10.6 分钟（A 约 4 分钟）。时延增加远超 token 增加，可能是服务端波动，这里只记录、不归因。

## 3. 配对比较（附噪声基准）

噪声基准（S3-11，`eval/bird/noise/deepseek-flash__off.json`）：同一配置两次运行之间翻转 1–4 题，平均 2.67。

| 对 | +F 对、A 错 | +F 错、A 对 | 不一致 | p（McNemar 精确） |
|---|---|---|---:|---:|
| DS 1：`9191b580` vs `0538db80` | 50, 258 | 77, 154, 159, 161 | 6 | 0.6875 |
| DS 2：`cb70f886` vs `020524a8` | 258 | 21, 77, 159, 161, 251, 295 | 7 | 0.125 |
| DS 3：`f99c8a00` vs `d9588758` | — | 154, 161, 251, 295, 464 | 5 | 0.0625 |
| hydrogen：`02931bb1` vs `7a246b12` | — | 87, 254, 307, 454 | 4 | 0.125 |

- DeepSeek 合计 A 64/150、+F 52/150。
- +F 自身三次之间的翻转：3、3、4（涉及 21、154、159、258、464），和 A 的噪声水平相当，说明 +F 不比 A 更不稳定，差距来自系统性的变化。
- **稳定的损失**（A 至少 2/3 对、+F 0/3 对）：77、161、251、295；其中 161 是 A 3/3。
- **稳定的收益**：258（+F 2/3、A 0/3）。
- hydrogen 上没有一道题是 +F 赢的。

## 4. 值相同、类型不同（你要求单列的一类）

口径：`detail.ex_set` 为真（结果集按值比较一致）但 `ex_official` 为假（官方比较含类型，判错）。配对报告中新增一行 "Same values, different types"，由 `store.types_only()` 统计。

| 对 | A 中这类题 | +F 中这类题 | 因 +F 新增 | 因 +F 消失 |
|---|---|---|---|---|
| DS 1 | 3, 168（2） | 168（1） | — | 3 |
| DS 2 | 168（1） | 168（1） | — | — |
| DS 3 | 168（1） | 3, 168（2） | 3 | — |
| hydrogen | 168, 419（2） | 168, 419（2） | — | — |

- 合计：DeepSeek A 4 题次、+F 4 题次；hydrogen 2 对 2。
- 第 3 题在 DeepSeek 上本身就在 A 内部来回出现（A r1 有，A r2、r3 没有），DS 3 中的"新增"是这种噪声，不是示例引起的。
- 168、419 在 A 和 +F 中都存在，与示例无关。
- **结论：没有任何一道题因为 +F 而稳定地新增"值对、类型错"。**

## 5. CAST AS REAL（→ DOUBLE PRECISION）是否改变了输出类型

方法：`scripts/bird_result_types.py` 以 `bird_ro` 身份重新执行每题记录的 `executed_sql`，记录结果中数值列的 Python 类型（float / Decimal / int），并统计 SQL 中浮点转换（`::float`、`DOUBLE PRECISION`、`REAL`）的次数。

| | A | +F |
|---|---:|---:|
| DeepSeek 每次运行中含浮点转换的 SQL | 0 | 2 |
| hydrogen 含浮点转换的 SQL | 1 | 4 |

结果类型发生变化的题：

- **60**：4 对中都由 Decimal 变为 float，四次都仍然判对（官方比较对数值容忍）。这是示例中 `CAST AS DOUBLE PRECISION` 写法被模型照搬的直接证据。
- **408**：Decimal+int 变为 int（写法变了，正确性不变）。
- **40**：类型有变化，正确性不受影响。

结论：**示例中的 DOUBLE PRECISION 确实改变了模型的输出类型，但只在少数题上，而且这些题都没有因此判错。** 方案 F-2 中"CAST AS REAL 保留并转写"的处理不需要改动；如果将来官方比较对 float/Decimal 更严格，这里是需要复查的地方。

## 6. 写法的变化

| 写法 | DeepSeek A → +F（150 题次） | hydrogen A → +F（50 题） |
|---|---|---|
| `INNER JOIN` | 0 → 35 | 0 → 21 |
| CTE（`WITH`） | 62 → 49 | 13 → 9 |
| `LIKE` | 27 → 26 | 10 → 9 |
| `T1` 式别名 | 0 → 1 | 0 → 3 |

模型明显模仿了 BIRD train 的风格（`INNER JOIN`、少用 CTE）。这本身无害，但与下面几道题的错误机制相关。

## 7. 逐题机制（只读结果，不据此改提示，S3-10）

- **161**（DeepSeek 稳定损失，A 3/3）：+F 改用顶层 `COUNT(DISTINCT)` 加 `GROUP BY`，而 A 用子查询；检索到的示例都是平铺的 `COUNT`，模型照搬了结构。
- **307**（hydrogen）：A 用 `IN` 子查询；+F 改写成 T1/T2/T3 的 JOIN 链，导致行重复、`SUM` 被放大。由示例引起。
- **454**（hydrogen）：用 `= 'SLE'` 代替 `LIKE`。示例池因方言过滤（F-2）不含 `LIKE` 示例，但整体 `LIKE` 用量几乎不变（10 → 9），属于个例。
- **251、295**（DeepSeek）：容易受噪声影响；A r1 也以同样方式错过（`circuitid`；列选择错误）。
- **87、254**（hydrogen）：在 A+V 上也丢过，说明这两题对提示中任何额外内容都敏感。
- **258**（唯一稳定收益）：机制未逐一核对。

## 8. 局限

- smoke 只有 50 题；DeepSeek 3 次重复、hydrogen 1 次。单对都不显著，结论基于方向一致而不是显著性。
- 只测了一组参数（k = 3、每库最多 2 条、BM25）。没有在 smoke 上调参，这是有意的（避免在 smoke 上过拟合）。
- 示例池是 train 的转写版本，排除了 12.1% 的方言风险示例（含全部 `LIKE` 示例）。池的分布与 mini-dev 不同，示例的 SQL 风格（T1 别名、`INNER JOIN`、少 CTE）与我们的提示要求不一致。
- 时延增加的原因未查。

## 9. 需要你决定的事

1. +F 是否退出累加链（我的建议：退出，与 A+V 一样作为负结果记录；代码和测试保留，默认关闭）。
2. 如果想再试一次，可能的变体（每项都要再跑 DeepSeek ×3，约 $0.02）：
   - 示例只给 question + evidence + SQL 的"模式"而不给完整 SQL；
   - 把示例块放在 schema 之前，并明确"写法以本库为准"；
   - k = 1；
   - 改用 Olist 自己的示例（中文场景，与 S3-14 一起考虑）。
   我倾向于先不试，直接进入 T6（+R 自修复，建在 A 上）。
3. T13 / Q3-9（DeepSeek holdout 配对）、S3-14（Olist 上重评列值提示）、Q3-2（jieba）仍待你确认。

## 复现

配对报告（`scripts/bird_compare.py <base> <new>`，需要完整 id）：

```powershell
.venv\Scripts\python.exe scriptsird_compare.py 0538db80-1300-4fe1-ad20-5c7812aa128c 9191b580-d37d-4ef1-afd2-7eec76dd5b6f
```

```powershell
.venv\Scripts\python.exe scriptsird_compare.py 020524a8-81d1-4e3c-b806-ff9ce895a260 cb70f886-c545-4d89-9b24-1f30ea5feb0f
```

```powershell
.venv\Scripts\python.exe scriptsird_compare.py d9588758-16ac-448f-956b-9f743e696c5f f99c8a00-11be-424d-82c1-f0dc49604da1
```

```powershell
.venv\Scripts\python.exe scriptsird_compare.py 7a246b12-10cb-495f-9160-4a7950e30dab 02931bb1-ee70-4204-9299-e800fc30eb9a
```

结果类型（以 hydrogen 为例，其余三对同理）：

```powershell
.venv\Scripts\python.exe scriptsird_result_types.py 7a246b12-10cb-495f-9160-4a7950e30dab 02931bb1-ee70-4204-9299-e800fc30eb9a
```
