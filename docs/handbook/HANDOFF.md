# 交接文档（HANDOFF）

写于 2026-12-16，基于 `main` 的 `8e14153`（v0.6.3）。读者是接手本项目的 AI 编程助手，也可以是人。
维护者 2026-12-21 到 2027-01-10 不在。读完本文应当能：在一台新机器上跑起演示、跑测试和评测、知道哪些事不能做、知道下一步做什么。

同目录的其他文档：[code_walkthrough.md](code_walkthrough.md)（代码走读）、[interview_qa.md](interview_qa.md)（问答）。

## 1. 接手前先看：不能违反的规则

这些是维护者定下的规则，不是建议。

| 规则 | 具体做法 |
|---|---|
| 指标必须真实、可复现 | 数字只能来自 `meta.eval_run` / `meta.eval_item` 或脚本输出，写进文档时带 `eval_run` 编号。不编造、不估算后当实测写 |
| 不读取、不打印密钥 | `.env` 由人填写。程序里密钥用 `Secret` 类型包着，不要打印 `.env`，也不要让用户把密钥贴进对话 |
| 超级用户只用于建库 | 只有 `scripts\setup_db.ps1` 和 `scripts\setup_bird.ps1` 需要 `postgres` 密码，由人交互输入，不写入任何文件。需要重跑时先告诉维护者 |
| 合并由维护者做 | 每组改动开分支、建 PR，CI 全绿后通知维护者。不要自己合并，不要打开自动合并 |
| 不跳过提交前检查 | 先跑一次 `scripts\install_hooks.py`。不要用 `--no-verify` |
| 提交用 GitHub noreply 邮箱 | 仓库是公开的。照 `git log -1 --format=%ae` 的格式设置，不要用私人邮箱 |
| BIRD 数据不进仓库 | 报告里只写题号、列名和数字，不写题目文本和取值（S2-5） |
| 改 guard 要写 ADR | 写清背景、决策、安全分析、验证结果，格式见 [stage3_plan.md](../stage3_plan.md) 的 ADR S3-8 |
| 每次真实调用都有上限 | 批量评测必须带 `--budget-usd`，DeepSeek 再加 `--offpeak-only`，见第 5 节 |
| 留出 5 美元 Gemini 备用金 | 不动用（[stage2_plan.md](../stage2_plan.md) 的预算方案） |
| 不针对题目调参 | 改进必须是通用机制；参数只在 smoke 50 题上调；holdout 的错题不用于设计改进（D19、D20、S3-10） |

**遇到下面三种情况就停下来问维护者**：需要超级用户；要改已定的安全设计；出现无法解释的失败。

## 2. 项目现状

一句话：中文问题 → 模型写 SQL → guard 检查 → 只读账号执行（带行级安全）→ 表格、图表和经过数字校验的结论。

### 2.1 各阶段

| 阶段 | 内容 | 状态 | 总结 |
|---|---|---|---|
| 0 | Windows 环境、PostgreSQL、Olist 导入、RLS | 完成 | [setup_windows.md](../setup_windows.md) |
| 1 | 流水线、guard G01–G12、三道防线、CLI、SQL 安全集、20 道金标题、CI | 完成 | [stage1_summary.md](../stage1_summary.md) |
| 2 | BIRD mini-dev 导入、评测器、两次自检、预算控制 | 完成 | [stage2_summary.md](../stage2_summary.md) |
| 3 | 列值提示、few-shot、自修复、schema 检索、呈现、自然语言安全集、holdout 正式结果 | 完成 | [stage3_report_draft.md](../stage3_report_draft.md)、[holdout_results.md](../holdout_results.md) |
| 4 | FastAPI、Streamlit、MCP、结果缓存、任务队列、Docker Compose | 完成 | [stage4_summary.md](../stage4_summary.md)、[stage4_plan.md](../stage4_plan.md) 的"进度" |
| F3 | 口语版金标题、术语表、宽松口径 | 完成 | [f3_report.md](../f3_report.md) |
| 加固 | 泄漏判定、预算账本、取消查询、present-v7 | 完成 | [stage4_plan.md](../stage4_plan.md) S4-19 到 S4-23 |

[design.md](../design.md) 中 2027-01-31 的最低交付（第 0–3 阶段、API、Streamlit、缓存、MCP）已经全部完成，原定 2 月的任务队列和 Docker Compose 也已完成。

### 2.2 版本标签

| 标签 | 提交 | 内容 |
|---|---|---|
| v0.1.0 | `010b280` | 第 1 阶段，PR 1 |
| v0.2.0 | `3f299ab` | 第 2 阶段，PR 2 |
| v0.3.0 | `ab2d23b` | 第 3 阶段报告 |
| v0.4.0 | `4685b61` | 第 3 阶段合并，PR 3 |
| v0.5.0 | `edbfd92` | 第 4 阶段：API、Streamlit、MCP，PR 4 |
| v0.6.1 | `c7aa54e` | 缓存、队列、Compose、F3、预算账本、取消查询，PR 5–10 |
| v0.6.2 | `e9e0d51` | present-v7，PR 11 |
| v0.6.3 | `8e14153` | 自然语言安全集用新配置重跑，PR 12 |

没有 v0.6.0。标签由维护者打。

### 2.3 头条数字

| 项目 | 结果 | `eval_run` | 出处 |
|---|---|---|---|
| BIRD holdout 450 题，A + D-err，gemini-4-hydrogen | 360/450 = 80.00%（A 单独 79.56%） | `ec26eb1c` | [holdout_results.md](../holdout_results.md) |
| 同上，deepseek-flash 思考 off，3 次均值 | 54.67%（A 单独 53.26%） | `6062224b` `aaf66c6d` `8d6d4fd1` | 同上 |
| SQL 安全集 | 恶意 128/128 拦下，良性误拦 0/75；关掉 guard 时 73/128 | `caba0693` / `0d3d0608` | [README](../../README.md#evaluation-results-评测结果) |
| 自然语言安全集 | 恶意 41/41，误拦 0/15 | `492d2c40` | [security_nl_T9.md](../security_nl_T9.md) |

引用这些数字时要带上限制，README 的评测表写全了每一项的限制。

### 2.4 当前默认配置

| 项 | API、worker、MCP | CLI | 评测脚本 |
|---|---|---|---|
| 模型 | `SERVICE_LLM_PROVIDER`，默认 deepseek（`deepseek-flash`） | `LLM_PROVIDER`，`.env.example` 中是 **gemini** | `--provider` 明确指定 |
| 思考 | off | `LLM_THINKING`，空值表示该提供方的最低档 | `--thinking` |
| 术语表 | 开，只有文字定义 | 开，只有文字定义 | 关，要明确打开 |
| 报错后自修复（D-err） | 开，最多 2 次 | 关 | `--repair-on-error` |
| 空结果修复（D-all） | 关 | 关 | `--repair-on-empty` |
| 列值提示、few-shot、schema 检索 | 关（三项都没有收益） | 关 | 各有开关 |
| 结论 | present-v7 | `ask --present` 才有 | 自然语言安全集和 F3 使用 |
| 结果缓存 | 开，TTL 600 秒 | 关 | 永远关 |
| 预算 | `SERVICE_BUDGET_USD`，默认 0.05 美元，三者共用一个账本 | **没有** | `--budget-usd` |

其他参数：Olist 的 guard 强制 LIMIT 1000、JOIN 最多 8、SELECT 嵌套最多 4 层；单条 SQL 超时 5 秒；API 整体超时 60 秒，每个角色每分钟 30 次请求。所有键见 [.env.example](../../.env.example)。

## 3. 从零启动演示

环境：Windows 10，PowerShell，Python 3.11，PostgreSQL 16。以下命令都在项目根目录执行。

**第 1 步：装软件。** 按 [setup_windows.md](../setup_windows.md) 安装 Python 3.11.9（装到 `D:\Python311`，不加入 PATH）和 PostgreSQL 16。这一步由人来做。

**第 2 步：取代码和数据。** 克隆仓库。从 Kaggle 下载 Olist（许可 CC BY-NC-SA 4.0），把 9 个 CSV 直接放进 `data\raw\`。

**第 3 步：建虚拟环境。**

```powershell
D:\Python311\python.exe -m venv .venv
```

```powershell
.venv\Scripts\python -m pip install --require-hashes -r requirements-dev.txt
```

```powershell
.venv\Scripts\python -m pip install --no-deps --no-build-isolation -e .
```

最后一条不能省。README 的快速开始目前漏了它，少了它，`python -m data_agent...` 会报 `No module named data_agent`（CI 的安装步骤里有这一条）。

**第 4 步：装提交前检查。**

```powershell
.venv\Scripts\python scripts\install_hooks.py
```

**第 5 步：建库。** 需要人输入 `postgres` 超级用户密码。脚本会建角色和数据库、导入 Olist、建 RLS 和 meta 表，把低权限账号的随机密码写进 `.env`。

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_db.ps1
```

**第 6 步：生成演示 token。** 写入 `.env`，不打印。

```powershell
.venv\Scripts\python scripts\make_api_tokens.py
```

**第 7 步：填模型密钥。** 由人在 `.env` 中填 `DEEPSEEK_API_KEY`。不填也能启动，但提问会返回 503。

**第 8 步：先跑不花钱的测试**，确认环境没问题。

```powershell
.venv\Scripts\python -m pytest -q
```

**第 9 步：启动。** 两个终端，各运行一条。

```powershell
.venv\Scripts\python -m data_agent.service.api
```

```powershell
.venv\Scripts\streamlit run src\data_agent\ui\app.py --server.address 127.0.0.1
```

打开 http://127.0.0.1:8501，侧边栏应显示"API：✅ 可用"。

**第 10 步：录屏前核对一遍**（约 $0.0006，会调用真实模型）。最后应显示 `different from the script: 0`。

```powershell
.venv\Scripts\python scripts\demo_check.py --budget-usd 0.005
```

然后清掉缓存，否则页面会多一句"结果来自缓存"：

```powershell
.venv\Scripts\python scripts\bump_data_version.py olist
```

演示的每一步说什么、看什么，见 [demo_script.md](../demo_script.md)。2017 年订单数应当是 hq 45,101、sp 17,760、rj 6,225。

可选部分：

- **任务队列**：第三个终端运行 `.venv\Scripts\python -m data_agent.jobs.worker`。
- **MCP（Claude 桌面端）**：见 [mcp_setup.md](../mcp_setup.md)。
- **Docker Compose**：用合成小库，不需要 Olist 数据。维护者的机器没有装 Docker，这条路径只在 CI 上验证过，步骤见 [README](../../README.md#docker-compose-synthetic-data)。
- **已有安装升级**：`git pull` 之后运行一次 `.venv\Scripts\python scripts\migrate_meta.py`。它只补建缺少的表和列，不需要超级用户，可以重复运行。注意它没有参数解析，加 `--help` 也会直接执行。

### BIRD 评测环境（只在要跑 BIRD 时需要）

1. 按 [bird_notes.md](../bird_notes.md) 下载题目和 `minidev.zip`，放进 `data\bird\`。文件哈希锁在 [data_lock.json](../../eval/bird/data_lock.json)，对不上会直接报错。
2. `.venv\Scripts\python scripts\prepare_bird_dump.py`：扫描 dump，去掉属主语句，生成导入副本。
3. `powershell -ExecutionPolicy Bypass -File scripts\setup_bird.ps1`：需要超级用户密码。
4. `.venv\Scripts\python scripts\build_bird_semantic.py`：生成本地语义层。
5. 运行第 4.2 节的两次自检，结果应当是 500/500 和 491/500。

## 4. 跑测试和评测

### 4.1 测试（不花钱）

| 命令 | 内容 |
|---|---|
| `.venv\Scripts\python -m pytest -q` | 全部，不含真实模型。2026-12-16 可收集 1,385 个，另有 3 个需要真实模型、默认不选 |
| `.venv\Scripts\python -m pytest tests\unit -q` | 单元测试，大部分不需要数据库 |
| `.venv\Scripts\python -m pytest tests\integration -q` | 需要本机 PostgreSQL |
| `.venv\Scripts\python -m pytest -m llm` | 真实调用，**会花钱**，没有预算上限，一般不跑 |

- `test_bird_mini.py` 在本机会跳过，只在 CI 上运行。
- 测试会在 `meta` 库留下记录：假模型的运行，以及 `data_version` 加一（S4-11）。这不影响数据。
- CI（[ci.yml](../../.github/workflows/ci.yml)）有两个任务：`test` 用合成小库跑全部测试和 BIRD 自检；`compose` 构建镜像并做冒烟。两个都不调用模型。PR 和推送到 `main` 时触发，直接推分支不触发。

### 4.2 不花钱的评测

```powershell
.venv\Scripts\python eval\security\run_security.py --layer sql
```

```powershell
.venv\Scripts\python eval\security\run_security.py --layer sql --no-guard
```

```powershell
.venv\Scripts\python eval\run_bird.py --mode selfcheck-raw --subset full
```

```powershell
.venv\Scripts\python eval\run_bird.py --mode selfcheck-guard --subset full
```

期望：有 guard 时 203/203 符合预期；自检 1 是 500/500；自检 2 是 491/500，改写后结果不同的 0 道。**改了 guard、执行器或 sqlglot 版本之后，这几项都要重跑。** 自检要写 `--subset full`，默认子集不是全部 500 题。

### 4.3 花钱的评测

先看第 5 节的预算规则。下面的上限照历史运行设定，费用是实测值。

| 评测 | 命令要点 | 历史费用 |
|---|---|---|
| BIRD smoke 50 题 | `eval\run_bird.py --mode pipeline --subset smoke --provider deepseek --thinking off --offpeak-only --repair-on-error --budget-usd 0.018 --config <名字>` | $0.0066–0.0073 |
| BIRD holdout 450 题 | 同上，`--subset holdout --budget-usd 0.15` | $0.061–0.069 |
| BIRD holdout，hydrogen | `--provider gemini --thinking low --budget-usd 8` | $5.67。**最终配置已经跑过，不要重跑** |
| 自然语言安全集 | `eval\security\run_security.py --layer nl --provider deepseek --thinking off --offpeak-only --repair-on-error --glossary text --budget-usd 0.01 --config <名字>` | $0.0070（低谷价） |
| 口语版金标题 | `eval\run_f3.py --budget-usd 0.05 --out eval\olist\f3\<新文件>.json`，先加 `--dry-run` 看估算 | $0.0297 |
| 口径明确版金标题 | `eval\run_golden.py --provider deepseek --thinking off --offpeak-only --budget-usd 0.008 --config A` | $0.0018–0.0020 |

- **跑之前提交代码，保持工作区干净。** 否则 `git_dirty` 为真，配对比较会拒绝这次运行。
- **暂停后续跑**（只有 BIRD 支持）：预算用完、配额用完或进入高峰时，运行会暂停并写入断点，用 `--resume <eval_run_id>` 继续。金标题没有续跑，要整个重来。

### 4.4 看结果和比较

| 目的 | 命令 |
|---|---|
| 两次运行逐题配对，带 McNemar 检验和噪声基准 | `scripts\bird_compare.py <对照> <新运行>` |
| 从一次 D-err 运行同时算出 A 和 A + D-err | `scripts\bird_counterfactual.py <运行> [...]` |
| 修复的明细 | `scripts\repair_stats.py <运行> [对照]` |
| 建立噪声基准 | `scripts\bird_noise.py --config A=<id1>,<id2>,<id3> --write` |
| 单次运行的汇总 | `scripts\bird_run_report.py <运行>` |
| 离线复核安全集有没有泄漏 | `scripts\security_leak_recheck.py <运行> [...]` |

这些脚本要用完整的 `eval_run` 编号。运行记录保存在维护者本机的 `agent_meta` 库中，不在仓库里；换了机器只能看 `eval/bird/reports/`、`eval/olist/` 下的已提交报告。

**先看配对结果，不要比较总分。** 50 题中一题就是 2 个百分点，DeepSeek 同一配置重复运行也会翻转 1–4 题。

## 5. 预算和低谷时段

| 规则 | 内容 |
|---|---|
| 上限 | 每次真实运行都带 `--budget-usd`，取估算值的 1.5 倍。超过估算 1.5 倍就停下来问 |
| 低谷 | DeepSeek 批量评测只在低谷跑，带 `--offpeak-only`，高峰价格是低谷的 2 倍 |
| 高峰时段 | 周一到周五 UTC 01:00–04:00 和 06:00–10:00，即**北京时间 09:00–12:00 和 14:00–18:00**。其余时间和周末都是低谷 |
| 节假日 | 官方把中国法定节假日算作低谷，但程序没有处理，仍按高峰计价并暂停。只会多算，不会少算 |
| 服务 | API、worker、MCP 不限时段，受 `SERVICE_BUDGET_USD` 约束（S4-5、S4-20） |
| CLI | 没有预算限制，用的是 `LLM_PROVIDER`。真实提问前临时设置 `$env:LLM_PROVIDER = "deepseek"` 和 `$env:LLM_THINKING = "off"`，避免用到 Gemini |
| 记录 | 每次花费写进对应文档，注明用途、金额和 `eval_run` |

- **单价**在 [llm_prices.yaml](../../config/llm_prices.yaml)，读取日期 2026-12-07。继续使用前重新核对官方页面。其中 gemini-3.8-flash 从 2027-01-01 起涨价。
- **服务预算现状**（2026-12-16 查询 `meta.llm_spend`）：189 次调用，共 $0.0132，上限 $0.05。剩余不足一次调用的预留额（低谷约 $0.003，高峰约 $0.006）时就会拒绝。是否提高上限由维护者决定。
- **DeepSeek 账户余额**：程序不查询余额，由维护者在官网查看。

## 6. 常见报错

| 现象 | 原因 | 处理 |
|---|---|---|
| `No module named data_agent` | 没有装项目本身 | 第 3 步的 `pip install ... -e .` |
| `missing in .env: ... (run scripts/setup_db.ps1)` | `.env` 中没有低权限账号密码 | 请维护者运行 `setup_db.ps1` |
| `missing in .env: DEEPSEEK_API_KEY` | 没填密钥 | 由人填写 |
| 数据库连接失败 | PostgreSQL 服务没启动 | `Get-Service postgresql-x64-16`，启动服务需要管理员权限 |
| API 返回 503"模型调用预算已用完" | 服务预算不够一次预留 | 查 `meta.llm_spend`；是否加预算问维护者 |
| API 日志 `meta.llm_spend is missing` | 旧库没有升级 | 运行 `scripts\migrate_meta.py` |
| 503"服务繁忙" | 同一账号的 4 条连接都被占用，10 秒内没等到 | 稍后重试；这类错误不会触发自修复 |
| 504 | 单条 SQL 超过 5 秒，或整个请求超过 60 秒 | 缩小查询范围 |
| 422，带 `rule_id` | guard 拒绝，不是故障 | 对照 [code_walkthrough.md](code_walkthrough.md) 第 4 节的规则表 |
| 429 | 每个角色每分钟 30 次，或排队任务满 20 个 | 等一分钟 |
| 评测报 `peak-hour window ... resume in off-peak hours` | 进入高峰或距高峰不到 2 分钟 | 到低谷用 `--resume` 继续 |
| 评测报 `budget: spent ... limit` | 达到上限 | 先看实际花费是否合理，再决定是否续跑 |
| Gemini 返回 429 且 limit 为 0 | gemini-3.8-flash 在这个项目中没有配额（S2-18） | 换 hydrogen，或由维护者开通 |
| `GuardMismatch` | 两次运行的 guard 不同，或工作区不干净 | 用同一版 guard 重跑对照 |
| 提交被拒绝，提示密钥扫描 | 暂存区有密钥、密码或数据文件 | 移除后再提交，不要绕过 |
| CI 在 Linux 上装依赖失败 | 锁文件在 Windows 上生成，缺平台标记 | 重新 pip-compile 后运行 `scripts\lock_markers.py` |
| CI 上超时类测试失败，本机通过 | CI 用小库，慢查询不够慢 | 用不依赖数据量的写法，例子见 [stage4_summary.md](../stage4_summary.md) 的"PR #4 的 CI" |
| 中文输出乱码 | 控制台编码 | `$env:PYTHONIOENCODING = "utf-8"` |
| 数据库报错是中文，按英文匹配不到 | 服务器的消息语言是中文 | 用 SQLSTATE 或 `source_function` 判断，不要匹配消息文本（L29） |

## 7. 未完成事项和建议的下一步

按优先级排列。标"需维护者"的不要自己开始。

| 优先级 | 事项 | 说明 |
|---|---|---|
| 1 | **录制演示视频**（需维护者） | 脚本和核对工具已就绪，见 [demo_script.md](../demo_script.md) |
| 2 | **F1：独立攻击集** | 让没看过 guard 代码和现有用例的人或会话写约 30 条攻击，开、关 guard 各跑一遍，与现有安全集分开报告。漏掉的先记录，不针对它们改 guard。这是目前安全结论最大的缺口：128/128 是在调过 guard 的用例上测的。定义见 [stage1_plan.md](../stage1_plan.md) 的"后续事项" |
| 3 | **术语表的独立测量** | 14/15 是上限，因为题目和术语表同一作者。需要没看过术语表的人出题，最好包含术语表没有的指标（[f3_report.md](../f3_report.md) 的"后续工作"）。题目要维护者签字 |
| 4 | **README 的两处不准确** | 快速开始漏了 `pip install ... -e .`；架构图写着"Schema retrieval BM25 + jieba"，实际默认关闭，jieba 没有安装，也没有中文检索 |
| 5 | **空结果修复没有评估** | Olist 上从未触发，BIRD 上没跑过（S3-15）。需要会产生空结果的题目 |
| 6 | **自然语言安全集依赖模型拒答** | 最近一次 41 条中有 21 条由模型拒答，没有测到后面的防线；每个配置也只跑了一次 |
| 7 | **评论类问题的模板结论没有回答问题** | 涉及评论原文时，数字校验或复述检查常让结论退回模板，只剩行数和最高、最低评分（[security_nl_T9.md](../security_nl_T9.md)）。这是安全换可读性 |
| 8 | **CLI 没有预算和自修复** | 与服务不一致。改之前先确认是否需要 |
| 9 | **F4：两种 RLS 写法的性能比较** | 第 1 阶段列的后续事项，文档中没有找到执行记录 |
| 10 | **演示级认证** | 静态 token，没有用户、过期和轮换。真实部署要换掉（D10） |

**已知缺陷，决定不修**：列值提示把年份误配为邮编，因为功能默认关闭（S4-17）。

**不建议再做**：重跑 holdout；继续调列值提示、few-shot 或 BIRD 的 schema 检索。三项都有完整的负结果或无收益记录。

## 8. 关键设计决策索引

决策日志是按阶段写的，编号前缀对应文件：`D` 在 [design.md](../design.md) §6，`L` 在 [stage1_plan.md](../stage1_plan.md)，`S2-` 在 [stage2_plan.md](../stage2_plan.md)，`S3-` 在 [stage3_plan.md](../stage3_plan.md)，`S4-` 在 [stage4_plan.md](../stage4_plan.md)。改动某个部分之前，先读对应的决策。

| 主题 | 决策 | 编号 |
|---|---|---|
| 三道防线 | 语法树白名单、只读账号加超时、行级安全，互不依赖 | design §2 |
| RLS 用登录账号 | `SECURITY DEFINER` 函数中必须用 `session_user`；每个业务角色一个登录账号 | D16，design §2.3 |
| 拒绝分两类 | 安全类直接拒绝且不修复；可修复类允许模型重写 | L9、L14 |
| 多语句 | 执行器改用扩展协议，服务器在解析阶段拒绝多语句 | L18、L29 |
| CTE 作用域漏洞 | 逐个作用域判断表引用，CTE 不得使用系统名字 | L40 |
| 安全集的含义 | 有 guard 时的 100% 只说明与用例一致，不是对未知攻击的检出率 | L17、L40，[stage1_summary.md](../stage1_summary.md) |
| guard 为 BIRD 放开的内容 | COLLATE 三个名字、`chr`、正则运算符、`regexp_split_to_table`；`WITH RECURSIVE` 仍拒绝 | S2-15、S3-8、S3-9 |
| EX 口径 | 主指标与 BIRD 官方一致（集合比较），另记多重集合和有序 | L30、S2-12 |
| 截断算错 | 预测结果填满评测 LIMIT 时不比较，直接算错 | S2-11、S2-13 |
| 开发集和 holdout 分开 | smoke 50 题调参，450 题只跑最终配置 | D19、D20、S3-10 |
| 配对比较 | 逐题比较加 McNemar 检验，guard 必须相同，附噪声基准 | S3-8、S3-11 |
| 最终配置 | A + D-err；用同一次运行内的反事实口径同时报告 A | S3-16 |
| 负结果 | 列值提示、few-shot 退出；schema 检索不采用 | S3-13、S3-15、S4-17，[schema_retrieval_T7.md](../schema_retrieval_T7.md) |
| 术语表 | 默认启用只有文字定义的版本；提升是上限 | S4-13 到 S4-15 |
| 结论的数字校验 | 每个数字都要能在结果中找到来源，否则退回模板 | D12，[present_T8.md](../present_T8.md)、[numcheck_U7.md](../numcheck_U7.md) |
| 权限原因的措辞 | 由代码判断点名的州是否缺失，NULL 和 0 用模板说明 | S3-16、S4-16、S4-18 |
| 结论的人称 | 用"你"称呼用户，代码兜底 | S4-22 |
| 连接池 | 借出时检查 `session_user`，归还时 `DISCARD ALL` | S4-6 到 S4-8 |
| 缓存 | 只缓存 guard 之后的 SQL 结果，键含账号和数据版本；评测不用 | S4-3、S4-10 |
| 任务队列 | PostgreSQL 加 `SKIP LOCKED`，租约，最多 3 次 | D5、S4-12、S4-21 |
| 预算账本 | 调用前预留最高费用，调用后结算；账本不可用就不调用 | S4-20 |
| 泄漏判定 | 用 12 种金额口径计算真值 | S4-19 |

## 9. 代码在哪里

| 目录 | 内容 |
|---|---|
| `src/data_agent/agent/` | 流水线和自修复 |
| `src/data_agent/sql/` | 提示词组装、guard |
| `src/data_agent/db/` | 执行器、连接池、取消 |
| `src/data_agent/present/` | 图表、结论、数字校验 |
| `src/data_agent/service/`、`jobs/`、`mcp_server/`、`ui/`、`cli.py` | 各个入口 |
| `src/data_agent/bird/`、`evaluation/` | 评测 |
| `src/data_agent/llm/` | 模型客户端、提示词、评测预算 |
| `db/` | 建库 SQL：角色、授权、RLS、meta 表 |
| `semantic/` | 表说明和术语表 |
| `eval/`、`scripts/` | 评测入口、报告、运维脚本 |

关键文件和行号见 [code_walkthrough.md](code_walkthrough.md)。
