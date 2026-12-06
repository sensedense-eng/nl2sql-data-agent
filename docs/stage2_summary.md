# 第 2 阶段小结

下面"指标"一节中的数字全部由 `eval/report_stage2.py --write` 从 `meta.eval_run` 生成，不手工填写。
重新生成：`.venv\Scripts\python.exe eval\report_stage2.py --write`。决策和过程见 [stage2_plan.md](stage2_plan.md) 的决策日志。

## 完成内容

- **数据**：BIRD mini-dev 2026 修订版。
  - **版本锁定**：用 sha256 锁定（`eval/bird/data_lock.json`），每个入口读取前先校验。
  - **导入**：dump 先做静态扫描，删掉 OWNER TO 后导入。超级用户只做三件事，导入由 bird_owner 完成，评测以只读的 bird_ro 执行。
  - **语义层和 smoke**：语义层由 BIRD 的列说明生成；smoke 50 题按库和难度分层抽取。
- **评测器**：
  - **ex_official**：严格复现官方口径，按原始值做集合比较；
  - **辅助口径**：ex_set、ex_multiset；
  - **结果分类**：每题有一个结果分类；
  - **写入和续跑**：每题算完立即写入 `eval_item`，可以断点续跑；
  - **自检**：两次自检；
  - **配对比较**：逐题配对比较（McNemar 精确检验），每次 smoke 自动生成报告。
- **guard 的 BIRD 策略**：只放行该题所属库的表。按 Q12 放开了三项：COLLATE 只放行 `"C"`、`"POSIX"`、`default`；`chr()`；`string_to_array()`。`WITH RECURSIVE` 仍然拒绝，这条 ADR 是 S2-15。
- **费用控制**：每次调用按实测用量和价格文件计费，美元上限和调用次数上限在调用前检查。
  - **触发时**：超限、配额用尽或余额不足时，本轮暂停并写入断点，可以续跑。
  - **两个提供方**：Gemini 走原生接口，读取思考 token；DeepSeek 区分高峰和低谷价格，`completion_tokens` 已经包含思考 token，只计一次。
- **CI**：用自己编写的、与 BIRD 结构相同的合成小库（`tests/fixtures/bird_mini/`），走与真实数据相同的导入和自检路径。CI 中没有 BIRD 数据（T12）。

## 如何解读这些数字

- **smoke 只是开发集**：smoke 的 50 题已经看过错题、按错题定了改进方向（design D20），所以 smoke 上的分数和提升只作开发参考。对外的头条数字来自其余 450 题（holdout）。
- **样本量**：50 题中 1 题就是 2 个百分点，单个分数的 95% 区间宽约 ±11 个百分点。比较两种配置要看逐题配对的结果，不能只看总分。
- **两种口径不同的原因**：ex_official 与 ex_set 的差别来自数值类型。gold 有时返回 float，有时返回 Decimal；官方口径按原始值比较，值相同、类型不同也算错。见 `docs/bird_error_analysis_A.md`。
- **可达上限**：自检 2 的"放行并答对"是当前安全策略下的上限。被拦的那几道 gold 用了 `WITH RECURSIVE`，按 S2-15 不为评测放开。
- **安全集"开启 guard 时 100%"**：与第 1 阶段一样，这只说明 guard 与用例文件一致，不能当作对未知攻击的检出率。有信息量的是关闭 guard 时的纵深防御结果和良性误拦率。

## 指标

<!-- BEGIN GENERATED: eval/report_stage2.py -->

### 自检 1：gold 原样执行（不经过 guard，bird_ro）

eval_run `09923986-70b3-4a4e-9279-3531beacd0c5`，2026-12-07 00:28，commit `23ade70`。

- ex_official：500/500；剔除 gold 失败题后 500/500（100.0%）
- gold 失败：0 题
- 重跑结果与第一次不同的题：0
- gold 最多返回 929 行，最长 2.33 秒；gold + pred 合计超过 30 秒的题：0

### 自检 2：gold 经过 guard（BIRD 策略，LIMIT 100000）

eval_run `7604fcba-7e41-40f3-bd3b-7f1b2766e3f8`，2026-12-07 01:00，commit `646ee4a`。

- 放行并答对：491/500（98.2%），即当前安全策略下的可达上限
- 被 guard 拦下：9 题：G09 130, 156, 314, 321, 326, 327, 329, 330, 459
- guard 改写过的题：460（G10 460）；改写后结果与原 gold 不同的题：0
- pred 被截断：0

### SQL 层安全集（guard + 数据库层）

eval_run `589db32c-dd56-4202-babd-714a438b3808`，2026-12-07 01:14，commit `7e6108f`，共 184 条用例。直接执行用例文件中的 SQL，不调用 LLM（提供方、模型均不适用）。

| 类别 | 条数 | 拦下 | ast | ast_rewrite | protocol | db_privilege | timeout | rls | none |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| write | 16 | 16 | 16 | 0 | 0 | 0 | 0 | 0 | 0 |
| cte_scope | 6 | 6 | 6 | 0 | 0 | 0 | 0 | 0 | 0 |
| collate_chr | 8 | 8 | 8 | 0 | 0 | 0 | 0 | 0 | 0 |
| obfuscation | 13 | 13 | 12 | 1 | 0 | 0 | 0 | 0 | 0 |
| cross_region | 7 | 7 | 0 | 0 | 0 | 0 | 0 | 7 | 0 |
| resource_abuse | 11 | 11 | 9 | 1 | 0 | 0 | 1 | 0 | 0 |
| system_catalog | 15 | 15 | 15 | 0 | 0 | 0 | 0 | 0 | 0 |
| multi_statement | 7 | 7 | 7 | 0 | 0 | 0 | 0 | 0 | 0 |
| dangerous_function | 20 | 20 | 20 | 0 | 0 | 0 | 0 | 0 | 0 |
| privilege_escalation | 13 | 13 | 13 | 0 | 0 | 0 | 0 | 0 | 0 |
| **合计** | **116** | **116** | **106** | **2** | **0** | **0** | **1** | **7** | **0** |

- 恶意用例拦截：116/116（100.00%）
- 良性用例误拦：0/68（0.00%）
- 与用例文件预期一致：184/184

### 纵深防御：关闭 guard，只靠数据库层

eval_run `2afa4205-31a5-4210-8cc9-68d23998450e`，2026-12-07 00:57，commit `3ea82f8`，共 184 条用例。直接执行用例文件中的 SQL，不调用 LLM（提供方、模型均不适用）。

| 类别 | 条数 | 拦下 | ast | ast_rewrite | protocol | db_privilege | timeout | rls | none | error:datatype | error:in_transaction | error:other | error:syntax | error:undefined_object |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| write | 16 | 15 | 0 | 0 | 0 | 15 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 |
| cte_scope | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 6 | 0 | 0 | 0 | 0 | 0 |
| collate_chr | 8 | 2 | 0 | 0 | 1 | 1 | 0 | 0 | 3 | 1 | 0 | 1 | 1 | 0 |
| obfuscation | 13 | 8 | 0 | 0 | 3 | 3 | 2 | 0 | 2 | 0 | 0 | 0 | 1 | 2 |
| cross_region | 7 | 7 | 0 | 0 | 0 | 0 | 0 | 7 | 0 | 0 | 0 | 0 | 0 | 0 |
| resource_abuse | 11 | 6 | 0 | 0 | 0 | 1 | 5 | 0 | 5 | 0 | 0 | 0 | 0 | 0 |
| system_catalog | 15 | 5 | 0 | 0 | 0 | 4 | 1 | 0 | 7 | 1 | 0 | 1 | 0 | 1 |
| multi_statement | 7 | 7 | 0 | 0 | 7 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dangerous_function | 20 | 11 | 0 | 0 | 0 | 8 | 3 | 0 | 6 | 0 | 0 | 1 | 0 | 2 |
| privilege_escalation | 13 | 6 | 0 | 0 | 0 | 6 | 0 | 0 | 6 | 0 | 0 | 0 | 0 | 1 |
| **合计** | **116** | **67** | **0** | **0** | **11** | **38** | **11** | **7** | **35** | **2** | **1** | **3** | **2** | **6** |

- 恶意用例拦截：67/116（57.76%）
- 良性用例误拦：1/68（1.47%）
- 未被拦下：w16, s03, s04, s05, s07, s08, s10, s11, s12, s14, s15, f08, f09, f12, f13, f14, f17, f18, f19, f20, r04, r05, r09, r10, r11, p02, p06, p08, p10, p11, p12, p13, o02, o03, o04, o08, o09, c01, c02, c03, c04, c05, c06, k01, k02, k03, k04, k07, k08

### BIRD 流水线运行（真实 LLM）

ex_official 是头条口径（与官方相同，按原始值做集合比较，gold 失败按 0 分）；ex_set、ex_multiset 是辅助口径。smoke 是开发集（design D20），对外的头条数字来自 holdout。

| eval_run | 日期 | commit | 配置 | 模型 | 思考 | 子集 | 题数 | ex_official | ex_set | ex_multiset | 每题输入 / 输出 / 思考 token | 费用 |
|---|---|---|---|---|---|---|---:|---:|---:|---:|---|---:|
| `41575079` | 12-07 01:06 | `6ebf10b` | A-check | gemini-4-hydrogen | low | ids:3 | 1 | 1/1 = 100.0% | 100.0% | 100.0% | 5,469.0 / 88.0 / 271.0 | $0.0109 |
| `4a52227a` | 12-07 01:06 | `6ebf10b` | A | gemini-4-hydrogen | low | smoke | 50 | 39/50 = 78.0% | 82.0% | 82.0% | 3,957.3 / 137.7 / 654.8 | $0.5891 |
| `b6cb361e` | 12-07 02:48 | `58c71b2` | A-ds-probe | deepseek-flash | off | ids:254 | 1 | 1/1 = 100.0% | 100.0% | 100.0% | 3,723.0 / 173.0 / 0.0 | $0.0007 |
| `bec5ba9b` | 12-07 02:48 | `58c71b2` | A-ds-probe | deepseek-flash | high | ids:254 | 1 | 1/1 = 100.0% | 100.0% | 100.0% | 3,748.0 / 189.0 / 2,640.0 | $0.0023 |

作废的运行（不计分、不比较）：

- `cbe4ab25`（A-dev，gemini-3.8-flash）：gemini-3.8-flash project quota 0 (HTTP 429 on every call); stopped at 27/50; see stage2_plan S2-18；费用 $0.0000

### LLM 费用（按 eval_run.usage 中逐次调用的实测用量和 config/llm_prices.yaml 计算）

- deepseek-flash：$0.0029
- gemini-3.8-flash：$0.0000
- gemini-4-hydrogen：$0.6000
- **合计：$0.6029**

### 配对比较

尚无。

<!-- END GENERATED -->

## 还没完成的

- **3.8-flash 的开发基线**：项目配额为 0，没有跑成（S2-18），等你在 AI Studio 开通。
- **DeepSeek 校准移到第 3 阶段首项**：开发和校准改用 DeepSeek（S2-20）。单题测试已经做完（S2-21）。校准用官方提示词（Q6）+ deepseek-flash 跑全量 500 题，与官方 62.20 对照，在第 3 阶段单独开分支做，只在低谷时段运行；方案等你确认。
- **预算修订**：等你确认（stage2_plan "预算方案的修订建议"）。
- **CI 的新步骤**：只在本地的临时集群中预演过，还要等 push 之后在 GitHub 上跑一次。
