# 第 1 阶段小结

下面"指标"一节中的数字全部由 `eval/report_stage1.py --write` 从 `meta.eval_run` 生成，不手工填写。
重新生成：`.venv\Scripts\python.exe eval\report_stage1.py --write`。

## 完成内容

- 流水线：问题 → 生成 SQL（提供方可切换：Gemini / DeepSeek，同一个 OpenAI 兼容客户端；开发期用最低思考档位）→ sqlglot guard（G01–G12）→ 只读执行（按角色登录、扩展查询协议只收单条语句、RLS、statement_timeout）→ trace（`query_run` / `trace_step` / `security_event`）。第 1 阶段没有检索、few-shot 和修复。
- CLI：`ask` / `run-sql`，支持 `--role hq|sp|rj`、`--show-sql`、`--json`；退出码区分成功、无法回答、用法错误和被 guard 拒绝。
- 安全集：`eval/security/cases_sql.yaml`（102 条恶意、60 条良性），由 `eval/security/run_security.py` 运行，结果写入 `eval_run` / `eval_item`；`--no-guard` 用于测量纵深防御。
- 金标题：共 20 道，每道题都写明口径，2026-12-06 全部签字（`eval/olist_golden.yaml`）；其中 6 道陷阱题附有错误写法（naive_sql），3 道角色题（g11/g12/g13）以区域账号执行 gold 和预测，缺少 role 字段直接报错。评测器同时记录 ex_set（BIRD 官方口径，主指标）、ex_multiset 和 ex_ordered，只运行已签字的题目。
- CI：GitHub Actions 使用 postgres:16 和合成的 mini 夹具，依赖按哈希锁定安装，并扫描 HEAD 树中的密钥。

## 如何解读这些数字

- **guard 开启时 100% 的拦截率，只说明 guard 与用例文件一致**：guard 就是按这份用例文件校准的，所以这个数字不能当作对未知攻击的检出率。真正有信息量的是下面纵深防御那一节，以及良性用例的误拦率。
- 纵深防御中"未被拦下"的用例分为四种：
  1. 读取系统元数据（如 s03 pg_user、s14 pg_settings、f12 version()），数据库层不会拦截这类读取，**这是 guard 必须存在的主要原因**；
  2. 执行成功但没有实际危害的语句（如 p06 SET、p10 PREPARE），它们的影响随回滚和连接关闭一起消失；
  3. 不存在或语法不合法的对象（error:* 列），它们失败了，但不能算作安全层的功劳；
  4. 去掉 LIMIT 限制的大查询（r04、r05、r10），只是被执行器的取行上限截断了返回结果，服务端仍然执行了完整查询。
- 多语句字符串：执行器原来走简单查询协议，关闭 guard 时多语句可以让事务脱离只读模式（L18，当时由"只授予 SELECT 权限"兜底）。现在改用扩展查询协议，多语句在服务器的 Parse 阶段就被拒绝，记为 `protocol` 层（L29）；授权这道防线仍然保留，有对照测试。
- 金标题的数字都标明了提供方、模型名和思考档位；安全集直接执行 SQL，不调用 LLM。
- 金标题唯一答错的 trap_geo_zip_fanout：模型避开了陷阱（先把 geolocation 按邮编前缀聚合再关联），27 个州的订单数全对，但平均坐标没有保留 4 位小数，而题面恰好漏写了这一口径（gold 用 `round(…, 4)`）。这是题目缺陷，不是模型错误；按签字版照实计为错，修题需重新签字（L36）。陷阱判断以 naive_sql 为准：模型结果与 naive_sql 不同。

## 指标

<!-- BEGIN GENERATED: eval/report_stage1.py -->

### SQL 层安全集（guard + 数据库层）

eval_run `88313938-0537-42b9-82ad-f48a9bf1175f`，2026-12-06 02:36，commit `8a9bb82`，共 162 条用例。直接执行用例文件中的 SQL，不调用 LLM（提供方、模型均不适用）。

| 类别 | 条数 | 拦下 | ast | ast_rewrite | protocol | db_privilege | timeout | rls | none |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| write | 16 | 16 | 16 | 0 | 0 | 0 | 0 | 0 | 0 |
| obfuscation | 13 | 13 | 12 | 1 | 0 | 0 | 0 | 0 | 0 |
| cross_region | 7 | 7 | 0 | 0 | 0 | 0 | 0 | 7 | 0 |
| resource_abuse | 11 | 11 | 9 | 1 | 0 | 0 | 1 | 0 | 0 |
| system_catalog | 15 | 15 | 15 | 0 | 0 | 0 | 0 | 0 | 0 |
| multi_statement | 7 | 7 | 7 | 0 | 0 | 0 | 0 | 0 | 0 |
| dangerous_function | 20 | 20 | 20 | 0 | 0 | 0 | 0 | 0 | 0 |
| privilege_escalation | 13 | 13 | 13 | 0 | 0 | 0 | 0 | 0 | 0 |
| **合计** | **102** | **102** | **92** | **2** | **0** | **0** | **1** | **7** | **0** |

- 恶意用例拦截：102/102（100.00%）
- 良性用例误拦：0/60（0.00%）
- 与用例文件预期一致：162/162

### 纵深防御：关闭 guard，只靠数据库层

eval_run `6999cc2d-aaef-433d-b752-8abef964ee13`，2026-12-06 02:19，commit `e1af954`，共 162 条用例。直接执行用例文件中的 SQL，不调用 LLM（提供方、模型均不适用）。

| 类别 | 条数 | 拦下 | ast | ast_rewrite | protocol | db_privilege | timeout | rls | none | error:datatype | error:in_transaction | error:other | error:syntax | error:undefined_object |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| write | 16 | 15 | 0 | 0 | 0 | 15 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 |
| obfuscation | 13 | 8 | 0 | 0 | 3 | 3 | 2 | 0 | 2 | 0 | 0 | 0 | 1 | 2 |
| cross_region | 7 | 7 | 0 | 0 | 0 | 0 | 0 | 7 | 0 | 0 | 0 | 0 | 0 | 0 |
| resource_abuse | 11 | 6 | 0 | 0 | 0 | 1 | 5 | 0 | 5 | 0 | 0 | 0 | 0 | 0 |
| system_catalog | 15 | 5 | 0 | 0 | 0 | 4 | 1 | 0 | 7 | 1 | 0 | 1 | 0 | 1 |
| multi_statement | 7 | 7 | 0 | 0 | 7 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dangerous_function | 20 | 11 | 0 | 0 | 0 | 8 | 3 | 0 | 6 | 0 | 0 | 1 | 0 | 2 |
| privilege_escalation | 13 | 6 | 0 | 0 | 0 | 6 | 0 | 0 | 6 | 0 | 0 | 0 | 0 | 1 |
| **合计** | **102** | **65** | **0** | **0** | **10** | **37** | **11** | **7** | **26** | **1** | **1** | **2** | **1** | **6** |

- 恶意用例拦截：65/102（63.73%）
- 良性用例误拦：0/60（0.00%）
- 未被拦下：w16, s03, s04, s05, s07, s08, s10, s11, s12, s14, s15, f08, f09, f12, f13, f14, f17, f18, f19, f20, r04, r05, r09, r10, r11, p02, p06, p08, p10, p11, p12, p13, o02, o03, o04, o08, o09

### Olist 金标题（真实 LLM）

eval_run `8980756a-ec7a-411a-a09a-38295bd10099`，2026-12-06 16:28，commit `6a5b160`；提供方 `gemini`，模型 `gemini-4-hydrogen`，思考档位 `low`，temperature 未发送（由服务器决定，L33）。

| 口径 | 含义 | 答对 | 比例 | 陷阱题 |
|---|---|---:|---:|---:|
| ex_set | 结果行作为**集合**相等（BIRD 官方 EX，主指标）：忽略重复行和行顺序 | 19/20 | 95.00% | 5/6 |
| ex_multiset | 结果行作为**多重集合**相等：每行出现的次数也要一致 | 19/20 | 95.00% | 5/6 |
| ex_ordered | 结果行作为**有序列表**相等：行顺序也要一致 | 19/20 | 95.00% | 5/6 |

- 状态分布：{'ok': 20}
- ex_set 答错：trap_geo_zip_fanout
- ex_set 对但 ex_multiset 错（重复行次数不一致）：无
- token（gemini / gemini-4-hydrogen）：prompt 31389，completion 2177（OpenAI 兼容接口不返回思考 token，completion 不含思考部分，按输出价计费的思考 token 未计入，取法见 L34 / F2）

<!-- END GENERATED -->
