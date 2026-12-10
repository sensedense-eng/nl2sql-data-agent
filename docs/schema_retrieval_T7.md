# T7 schema 检索：省成本实验（smoke 50）

日期：2026-12-08。代码 `26e23ac`（stage-3，工作区干净），guard 文件与对照运行相同（配对比较的 `same_guard` 检查通过）。
实现见 `src/data_agent/schema/retriever.py`，离线检查见 `scripts/schema_retrieval_recall.py`。按 D18，这个实验不进累加链。
所有数字来自 `meta.eval_run` / `meta.eval_item`、`eval/bird/reports/paired_*` 和 `eval/bird/reports/schema_retrieval_*.json`。只记题号、表名和数字（S2-5）。

## 1. 结论

- **在 BIRD 上，schema 检索省得很少，EX 也没有可见的变化。**
  - 输入 token 每题少 13–16%；
  - 但 DeepSeek 的费用主要由缓存决定，hydrogen 的费用主要花在思考 token 上，所以整次运行的费用只少了 4–9%。DeepSeek r1 是例外：缓存命中少，费用反而多了 76%。
- **EX 的变化在噪声范围内**：
  - DeepSeek 3 次合计 64/150 对 64/150；
  - hydrogen 38/50 对 40/50（p = 0.5）。
- **原因**：BIRD 的库很小（每库 3–13 张表），完整 schema 本来就放得下（design §3.4 的依据）。要让 gold 用到的表都留在提示里，就只能删掉很少的表。
- **建议**：BIRD 上不采用，代码保留、默认关闭。检索的价值要在表更多的 schema 上才能体现。Olist 只有 9 张表，中文检索还需要 jieba（Q3-2），所以也不急于做。

## 2. 方法和参数（离线，不调用 LLM）

- **打分**：每张表一个文档，包括表名（计 2 次）、列名和表、列的描述；名称在下划线和 camelCase 处拆开。问题加 evidence 作为查询，按 BM25 打分。
- **选表**：保留得分不低于最高分 min_ratio 倍的表，最多 k 张。
- **两条补充规则**：
  - 桥接：如果一张表有外键同时指向两张已保留的表，把它加入；
  - 父表：已保留的表通过外键引用的表，全部加入。
- **不检索的情况**：库只有 3 张表或更少，或者没有任何表得分，就保留整份 schema。
- guard 的表白名单不变，检索只缩短提示。

**参数只在 smoke 上选（D19）**。网格是 k ∈ {1..5} × min_ratio ∈ {0, 0.2, 0.4} × 桥接开关 × 父表开关，结果见 `eval/bird/reports/schema_retrieval_grid_smoke.json`。

- **最初没有父表规则时**：最好也只有 43/50 题的 gold 表全部保留。漏掉的多是被引用的维表，例如 races、account、event、publisher、colour，所以加了父表规则。
- **加了父表规则之后**：覆盖率最高是 49/50。在达到 49/50 的组合中，节省最多的是 k = 4、min_ratio = 0.2、两条规则都开：schema 文本少 13.7%，平均每题保留 4.78 张表。
- **代价曲线**：想省得更多，就要漏表。省 25% 时覆盖 46/50，省 31% 时覆盖 38/50。
- 唯一没覆盖的是 349（superhero，漏了 colour）。

**按库的节省**（smoke，schema 字符数）：

| 库 | 节省 |
|---|---|
| financial、formula_1、debit_card_specializing | 约 33% |
| codebase_community | 29% |
| european_football_2、student_club | 约 17% |
| card_games | 10% |
| superhero | 9% |
| california_schools、thrombosis_prediction、toxicology | 0（表太少，整份保留） |

## 3. 运行（A + D-err + 检索，与同一 smoke 上的 A + D-err 配对）

| 运行 | 对照 | 正确（对照 → 检索） | 不一致（检索对 / 检索错） | p | 输入 token | 费用 |
|---|---|---|---|---:|---:|---:|
| DS r1 `1843a801` | `d84d3f97` | 22 → 21 | 98、221 / 50、77、251 | 1.0 | −12.9% | $0.006561 → $0.011552（+76%） |
| DS r2 `1b1043b4` | `6daceca7` | 22 → 21 | 464 / 50、221 | 1.0 | −13.0% | $0.006758 → $0.006499（−3.8%） |
| DS r3 `69465ec3` | `5d7d62c8` | 20 → 22 | 98、239、245 / 50 | 0.625 | −15.7% | $0.007321 → $0.006666（−8.9%） |
| hydrogen `b3e1d18f` | `ec10b470` | 38 → 40 | 87、460 / — | 0.5 | −16.1% | $0.598897 → $0.558370（−6.8%） |

- **噪声基准**（DeepSeek 同一配置两次运行之间翻转 1–4 题）：r1 的不一致是 5 题，超出范围；r2、r3 分别是 3、4 题，在范围内。合计 64/150 对 64/150。
- **哪些差异不是检索造成的**：460、464 所在的 thrombosis_prediction 库只有 3 张表，检索不生效，提示词与对照逐字相同，所以这两题的差异只能是两次运行之间的随机波动。221 在对照中本来就时对时错（+R 报告 §3）。
- **第 50 题**：3 次都由对变错，题目所在的 card_games 库也确实被检索删掉了表。但这题 gold 用到的表（cards、rulings）都留在提示里，所以不是漏表造成的。具体原因没有做逐题分析，不做归因。
- **DeepSeek r1 费用升高**：输入 token 少了，但缓存命中从 173,046 降到 115,062 个 token，所以费用反而升高。检索让每题的提示前缀不同，可能影响缓存命中，但 r2、r3 的命中率没有下降，所以这只是一次观察，不做归因。
- **hydrogen**：费用中思考 token 占大头，输入少 16% 只让整次运行便宜了 6.8%。
- **时延中位数**：
  - DeepSeek：1.10、1.12、1.22 s，对照是 1.35、1.37、1.34 s；
  - hydrogen：4.0 s，对照是 5.4 s。hydrogen 的时延受服务端波动影响（+R 报告 §4），不归因于检索。
- **预算**：DeepSeek 每次上限 $0.015，3 次合计 $0.0247；hydrogen 上限 $1，实际 $0.5584。全部在低谷时段运行（DeepSeek 的 156 次调用都在低谷时段，UTC 16:37–16:45）。

## 4. 复现

```powershell
.venv\Scripts\python.exe scripts\schema_retrieval_recall.py --grid
```

```powershell
.venv\Scripts\python.exe scripts\bird_compare.py d84d3f97-de00-414b-884c-b45e17aac565 1843a801-109c-4a1d-a7bb-cb20abb01072
```

另外三对：
- `6daceca7-274f-4237-9d5a-0c1f21fab2cc` 对 `1b1043b4-e1c1-4f8d-bbd9-419139a8259a`；
- `5d7d62c8-f4f1-43fb-a87d-8282801d7b6d` 对 `69465ec3-18f2-460d-a5bc-b65fe6599e8d`；
- `ec10b470-7b81-4553-b562-81103ad461b4` 对 `b3e1d18f-cb1b-472b-b832-bd3a24363520`。

运行命令（已在 `26e23ac` 上执行）：

```powershell
.venv\Scripts\python.exe eval\run_bird.py --mode pipeline --subset smoke --repair-on-error --schema-retrieval --config T7-Derr-ret-ds-r1 --provider deepseek --thinking off --offpeak-only --budget-usd 0.015 --compare-to d84d3f97-de00-414b-884c-b45e17aac565
```
