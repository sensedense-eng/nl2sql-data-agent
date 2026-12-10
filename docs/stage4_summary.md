# 第 4 阶段小结：API、Streamlit、MCP（可演示版本）

本文写于 2026-12-11，分支 `stage-4`。计划和决策日志见 [stage4_plan.md](stage4_plan.md)。

## 结论

- 2026-12-20 的可演示版本已完成：FastAPI、Streamlit 前端、MCP Server、数字校验改进、README 和演示脚本。
- 三个入口都调用同一个 `Service` → `Pipeline` → guard → 只读执行器，没有绕过 guard 直接执行 SQL 的路径。
- 角色永远不是请求参数：
  - API 由演示 token 决定角色；
  - MCP 由启动参数 `--role` 决定；
  - 每个角色有自己的数据库账号和连接池。
- 第 3 阶段的指标没有回归，数字见下文"回归"。
- 本阶段 DeepSeek 实际花费 $0.0085，预算 $0.05。

## 各项结果

| # | 内容 | 提交 | 验证 |
|---|---|---|---|
| U7 | numcheck present-v3：问题中的年份和日期算作数字来源；订单号等字母数字编号要与结果整体一致；ISO 日期时间按日期处理 | `9b3d0e8` `ed87e40` `01a36f4` | 正常对照组的模板回退从 4/15 降到 1/15（两次重测 `980703a2`、`e86934b9`）；间接注入 7/7 仍被拦，canary 0 次。见 [numcheck_U7.md](numcheck_U7.md) |
| U1 | 新增依赖 fastapi、uvicorn、httpx、psycopg-pool、streamlit、mcp；重新生成带哈希的锁文件；pywin32 的平台标记由 `scripts/lock_markers.py` 补上；`scripts/make_api_tokens.py` 生成三个演示 token | `84ea2ad` | 锁文件在 Linux 上能否安装由本 PR 的 CI 验证 |
| U2 | 连接池：每个（数据库, 账号）一个池；借出时检查 `session_user` 和只读状态；归还时在 autocommit 下执行 `DISCARD ALL`；Pipeline 线程安全 | `809963a` | `test_pool.py` 8 个用例，池大小 1 和 4 各跑 20 轮无失败；同一连接借出、归还 25 次，每次 `prepare=True` 都成功，归还后仍为只读（S4-7） |
| U4 | FastAPI：`POST /query`、`GET /runs/{id}`、`GET /runs/{id}/trace`、`GET /health`；演示 token、限流、请求大小上限、固定的错误文案、trace 字段白名单、服务预算 | `95f9af9` `f0b170c` | 单元测试 12 个，集成测试 12 个；真实模型冒烟 7 个请求合计 $0.001001：三个角色问同一问题得到各自范围的数据，恶意请求被模型拒答 |
| U5 | Streamlit：只通过 HTTP 调用 API，token 保存在 Streamlit 服务端 | `fd9cd6f` `f212b04` | `test_ui.py`（AppTest + 假 API）、`test_ui_isolation.py`（静态导入检查）；在浏览器中实际操作了演示脚本的三段 |
| U6 | MCP Server（mcp 2.3.0 `MCPServer`，stdio）：`list_tables`、`describe_table`、`run_sql`、`ask`；角色由 `--role` 固定；`--no-ask` 不调用模型 | `c332899` | `test_mcp.py` 6 个；另外用真实 stdio 子进程从 `C:\` 启动测试：sp 只看到 SP 的数据，`DROP` 被 G04 拒绝 |
| U8 | README（Mermaid 架构图、快速开始、API 状态码、4 张截图）；[demo_script.md](demo_script.md) | `f212b04` | 截图来自本地实际运行；脚本中的数字用 `run_sql` 实测：2017 年订单 hq 45,101，sp 17,760，rj 6,225 |
| U3 | 结果缓存 | — | **顺延**，见下文 |

## 回归（2026-12-11，工作区干净，HEAD `f212b04`）

| 项目 | 第 3 阶段 | 本次 |
|---|---|---|
| 全部测试 | 1095 通过（U2 之后） | **1129 通过**，1 个跳过（`test_bird_mini`，只在 CI 中运行），3 个未选中（需要真实模型，默认不跑） |
| SQL 安全集（开启 guard） | 203/203 | **203/203**：恶意用例 128/128 拦下，良性用例误拦 0/75 |
| BIRD 自检 2（`--subset full`） | 491/500，改写后结果不同的 0 道 | **491/500**（eval_run `fa8448d3`）：被拦的仍是 9 道 G09（130、156、314、321、326、327、329、330、459）；460 道被 G10 改写，改写后结果不同的 0 道 |
| Olist 金标题重放（FakeLLM） | 20/20 | **通过**：`-k golden` 共 88 个用例全部通过 |

说明：正式运行前，我误跑了一次不带 `--subset` 的自检 2（默认子集，不是全部 500 题），它也写入了一条 eval_run。那次运行不作为回归结果，上表只引用 `fa8448d3`。

## 费用

| 用途 | 花费 |
|---|---|
| U7 重测两次（DeepSeek，非高峰时段） | $0.0070 |
| API 冒烟（7 个请求） | $0.0010 |
| Streamlit 中实际提问 4 次（含截图） | $0.0005 |
| MCP（全部用 `--no-ask` 或假模型） | $0 |
| **合计 / 预算** | **$0.0085 / $0.05** |

`meta` 中自 `SERVICE_BUDGET_SINCE` 起，`source = api` 或 `mcp` 的运行合计 $0.001455。注意：这个起始日期按 meta 库会话的时区（Asia/Shanghai）解释，函数说明已更正。

## 决策（S4-1 到 S4-9）

全文见计划中的决策日志。与你的审核直接相关的几条：

- **S4-7**：归还连接时执行 `DISCARD ALL` 就够了，`prepare=True` 不受影响。原因是 psycopg 3.3.9 在 ROLLBACK 和 DISCARD ALL 后会清空客户端的预编译缓存。测试中同一连接复用 25 次。
- **S4-8**：`busy`（池中没有空闲连接）和 `connection` 错误不触发自修复，直接返回 503。
- **S4-9**：MCP 工具收到未声明的参数（如 `role`）时，SDK 忽略它而不是报错。测试证明传 `role=hq` 后仍然只看到 SP 的数据。

## 已知问题

- **地区角色的结论中范围说明重复**：模型按提示词写一句范围说明，代码又追加一句固定说明。这是第 3 阶段的设计（固定说明不依赖模型）。要去掉其中一句就得改提示词并重测，本阶段不改。
- **演示 token 只是演示级认证**：静态 token 写在 `.env` 中，每个角色一个；API 只监听 127.0.0.1。
- **API 的运行记录中包括集成测试产生的记录**：测试用假模型，费用为 0，不影响预算合计，但 `source = api` 的运行数会偏多。

## 顺延

- **U3 结果缓存**，连同 Q4-4（数据版本表）和 Q4-5（TTL）。原因：单人演示感知不到缓存。design D13 把缓存列在 1 月底的最低交付中，所以在 12 月 20 日之后、1 月 31 日之前补做，方案保留在计划的"U3 设计"中。
- **异步任务队列和 Docker Compose**：按你最初的要求顺延到 2 月。计划中写的条件（1–9 全部完成，且 2027-01-24 前还有至少 3 个工作日）从时间上看是满足的；但你给的执行顺序中没有这一项，所以我没有做。是否提前，由你决定。

## 需要你做的

1. 在 Claude 桌面端按 [mcp_setup.md](mcp_setup.md) 加载一次 MCP Server，确认能列出工具（完成标准 6）。
2. 审核并合并 PR。
