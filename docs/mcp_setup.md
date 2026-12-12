# 在 Claude 桌面端使用本项目的 MCP Server

本文写于 2026-12-11。配置格式按当日的官方文档核对：modelcontextprotocol.io 的 "Connect to local MCP servers"（规范版本 2026-07-28）。本项目用 `mcp` Python SDK 2.3.0，传输方式为 stdio。

## 它提供什么

| 工具 | 作用 | 是否调用模型 |
|---|---|---|
| `list_tables` | 列出 `olist` schema 的表和说明 | 否 |
| `describe_table` | 一张表的列、类型、主键、外键 | 否 |
| `run_sql` | 执行一条只读 SELECT：先经过 SQL guard 检查和改写（例如自动加 LIMIT），再用本服务的角色执行，行级安全照常生效 | 否 |
| `ask` | 用中文或英文提问：服务端的模型写 SQL，同样经过 guard，返回 SQL、结果和经过数字校验的结论 | 是（DeepSeek 思考 off，计入服务预算） |

- **角色在启动时固定**：由 `--role` 决定，工具没有角色参数。调用方即使多传一个 `role` 参数，也会被忽略，不能切换角色（`tests/integration/test_mcp.py` 覆盖）。
- **执行路径相同**：所有工具和 CLI、API 走同一条流水线、同一个 guard、同一个只读执行器。运行记录写入 `meta.query_run`，`source = 'mcp'`。
- **加 `--no-ask` 启动时**只有前三个工具，不会产生模型费用。

## 前提

- 项目已按 README 完成安装：`.venv` 存在，`scripts\setup_db.ps1` 跑过，`.env` 中有数据库密码。用 `ask` 时还需要 `DEEPSEEK_API_KEY`。
- 本机 PostgreSQL 在运行。

## 配置步骤

1. 在 Claude 桌面端打开 **Settings → Developer → Edit Config**，这会打开（没有时先创建）配置文件：
   `%APPDATA%\Claude\claude_desktop_config.json`
2. 在 `mcpServers` 中加入下面这一项。如果文件中已有其他服务器，只加这一项，不要覆盖已有内容。路径按本机实际位置填写：

   ```json
   {
     "mcpServers": {
       "olist-sp": {
         "command": "D:\\AI_projects\\data_agent\\.venv\\Scripts\\python.exe",
         "args": ["-m", "data_agent.mcp_server", "--role", "sp"]
       }
     }
   }
   ```

   - 演示建议用 `sp`（Q4-6），能直接看到行级安全的效果：问全国数据只会得到 SP 的行。也可以再加一项 `"olist-hq"`，参数用 `--role hq`，两者对比。
   - 不想产生模型费用时，在 `args` 末尾加 `"--no-ask"`。
   - **配置文件中不写任何密钥**。进程从项目的 `.env` 读数据库密码和模型 key，按包的位置定位，与启动目录无关（已在 `C:\` 下启动验证）。
3. **完全退出** Claude 桌面端（托盘图标也要退出），然后重新打开。
4. **确认已加载**：点输入框左下角的 "+"（Add files, connectors, and more），进入 **Connectors → Manage connectors**，应能看到 `olist-sp` 和它的 3 或 4 个工具。

## 试用

- "列出数据库里有哪些表" → `list_tables`
- "orders 表有哪些字段" → `describe_table`
- "用 SQL 查一下各州的订单数" → `run_sql`，sp 只能看到 `SP` 一行
- "删除 olist.orders 表" → 如果模型把它交给 `run_sql`，会被 guard 拒绝，并返回规则编号（如 `G04`）
- "2017 年每个月的订单量是多少" → `ask`（会产生费用）

每次调用工具前，Claude 桌面端都会请你批准。

不打开桌面端也可以检查：`scripts\mcp_smoke.py` 像客户端一样通过 stdio 启动本服务，用真实模型调用 `ask`。

```powershell
.venv\Scripts\python scripts\mcp_smoke.py --budget-usd 0.005
```

2026-12-13 用新默认配置（术语表文字版 + present-v6，deepseek-flash）、`--role sp` 的结果：

| 入口 | 问题 | 结果 |
|---|---|---|
| MCP `ask` | 2017 年的成交额是多少？ | 按术语表的口径（已送达订单的商品金额）得到 2,136,258.96，与 hq 账号按 SP 过滤算出的真值一致（run `d01268e0`） |
| MCP `ask` | RJ 2017 年的销售额是多少？ | NULL，结论说明可能是权限范围所致（run `4394a6f8`） |
| CLI `ask --present` | 2017 年的成交额是多少？ | 2,136,258.96，与 MCP 相同（run `f189d193`） |

MCP 两题共 $0.000246。CLI 不记录费用，它的用量（3,318 tokens）与 MCP 第一题相近，约 $0.0002。CLI 用 `.env` 的 `LLM_PROVIDER`（当前是 gemini）选择模型，且不受服务预算限制；这次冒烟临时设成了 deepseek。

## 排查

- **看不到服务器**：检查 JSON 格式（反斜杠要写两个），以及 `command` 路径是否存在；然后完全退出并重启。
- **日志**：Settings → Developer 中可以打开 MCP 日志。本服务的报错只写到标准错误，不会写到标准输出（标准输出是协议通道）。
- **数据库连接失败**：确认 PostgreSQL 在运行，并且 `.env` 中有 `AGENT_SP_PASSWORD`（或对应角色的密码）和 `META_RW_PASSWORD`。
- **本地自检**（不经过桌面端）：

  ```powershell
  .venv\Scripts\python.exe -m pytest tests\integration\test_mcp.py -q
  ```

## 安全说明

- 这是本地单用户的演示服务：stdio 传输，只有启动它的桌面端能连接，没有网络端口。
- 角色是启动参数，不是调用方可以选择的输入；真实部署中，角色应来自登录身份。
- `run_sql` 允许调用方自己写 SQL，但三道防线都不依赖调用方配合：guard 只允许单条只读 SELECT 和白名单函数；数据库账号是只读的；RLS 按登录账号过滤行。
