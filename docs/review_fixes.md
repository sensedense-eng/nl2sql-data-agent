# 审查问题修复（fix/review-1）

来源：`D:\AI_projects\review_data_agent.md`（2026-12-18 只读审查，9 条）。这个分支只修其中 4 条：已在本机复现的第 1、2、3 条，以及作业 worker 遇错退出（第 4 条）。其余 5 条只记录，不修。

所有回归测试都在 `tests/unit/test_review_fixes.py`，只用替身，不需要数据库或模型。

## 测试结果

- 修复前：新增的 14 个测试中 13 个失败。唯一通过的是对照用例"带 Content-Length 的小请求照常处理"。
- 修复后：14 个全部通过。后来把 R1 的测试拆成两个（见 R1），共 15 个。
- 全量测试：在没有 `.env`、没有数据库的工作区里跑，修复前 1072 通过、12 失败、12 错误；修复后 1086 通过，失败和错误还是原来那 24 个。它们需要本地 PostgreSQL 或 BIRD 数据，与本次修改无关。
- 在原检出、带本地数据库的完整测试（2026-12-18，默认排除 `llm` 标记）：见下方"带数据库的完整测试"。
- 没有跑到的：`tests/integration/test_api.py`、`test_jobs.py` 需要数据库，在这个环境里全部跳过。**合并前请在装好数据库的机器上跑一遍 `python -m pytest`。**

## R1 请求超时后，工作仍在后台继续

**问题**：`POST /query` 等待 `API_TIMEOUT_S` 后返回 504，但没有取消对应的工作：正在跑的查询和模型调用会执行完，预算照扣；还在线程池里排队的请求，调用方放弃后仍会执行。

**复现**：超时设为 1 秒、`ask()` 耗时 3 秒、并发 16 个请求。16 个都返回 504，但 16 次 `ask()` 全部执行完，其中 8 次是在调用方收到 504 之后才开始的。

**修法**（`service/api.py`）：
- 每个请求建一个 `CancelToken`，传给 `Service.ask`。作业队列用的也是这套机制，管线会在每一步之前检查它，执行器会取消正在运行的语句。
- 超时后先 `fut.cancel()`：还在排队的请求直接丢弃，永远不会开始。
- 已经开始的请求，每 0.5 秒调用一次 `token.cancel()`，直到它结束。原因是取消请求如果恰好在语句开始之前到达，PostgreSQL 不会生效，见 `db/cancel.py`。

**测试**：
- `test_deadline_cancels_running_work`：并发 12 个请求，超时 0.5 秒；开始执行的每一个都因收到取消而结束，而不是跑满 3 秒。
- `test_request_still_queued_at_its_deadline_never_starts`：先用 8 个不响应取消的请求占满线程池，第 9 个请求排队到超时，返回 504；放开前 8 个之后，第 9 个始终没有开始执行。

最初版本只有一个测试，断言"最多 8 个开始执行"。在有数据库的完整测试中它失败过一次（9 个开始执行）。原因是测试写得太严，不是代码有问题：被取消的请求会立即让出线程，此时还在排队、自己尚未超时的请求可以开始执行，到它自己的截止时间再被取消。所以拆成上面两个结果确定的测试。新的排队测试在 main 的代码上失败（第 9 个请求在线程空出后照样执行），修复后通过。

## R2 不带 Content-Length 的请求体绕过 8 KB 上限

**问题**：中间件只检查 `Content-Length`。用分块传输（`Transfer-Encoding: chunked`）时没有这个头，检查直接放行；而 FastAPI 会在校验令牌之前读入整个请求体并解析 JSON，所以没有令牌也能让服务读入任意大的请求体。

**复现**：20 MB 的分块请求，带令牌时返回 422（请求体已完整读入并解析），不带令牌时返回 401。两种情况都没有被 413 拦下。

**修法**（`service/api.py` 的 `limit_body`）：请求头里只要有 `Transfer-Encoding`，就在读取请求体之前直接返回 **411**。

这是两种方案里较保守的一种。另一种是边读边计数，超过 8 KB 再返回 413，但那仍会先读入最多 8 KB，而且要包装 ASGI 的 `receive`，代码更多，出错的地方也更多。本项目自己的客户端（Streamlit 界面、`scripts/api_smoke.py`、`scripts/demo_check.py`）都用 httpx 的 `json=` 发送，总会带 `Content-Length`，不受影响。

令牌校验的顺序没有改：请求体上限对所有请求生效，在校验令牌之前；有了上限，未认证的请求最多只能让服务读入 8 KB。

**已知取舍**（2026-12-18 确认采用）：任何带 `Transfer-Encoding` 的请求都返回 411，包括请求体很小的分块请求。不带 `Content-Length` 的第三方客户端（例如某些流式上传库、HTTP/1.1 代理把请求改成分块）会被拒绝，需要改为一次性发送请求体。以后如果确有这类客户端，再改成边读边计数。

**测试**：`test_chunked_body_is_refused_before_it_is_read`（带令牌、不带令牌各一次，2 MB 分块请求体，期望 411 或 413）；`test_small_bodies_with_content_length_still_work`（对照）。

## R3 NaN、Infinity 和数值数组导致 500

**问题**：`jsonable` 把 `Decimal('NaN')` 转成 `float('nan')`，原样放进响应；Starlette 的 `JSONResponse` 用 `allow_nan=False`，于是抛出 `ValueError`，调用方收到 500。作业路径上，`Jsonb` 会写出 PostgreSQL 不接受的 `NaN`。

修复时还发现，数组列（例如 `array_agg(price)` 得到的 Decimal 列表）不会逐个元素转换，`json.dumps` 遇到 Decimal 会报错，同样是 500。

**复现**：直接调用 `JSONResponse({"rows": [[jsonable(Decimal("NaN"))]]})`，抛出 `ValueError: Out of range float values are not JSON compliant`。

**修法**（`service/api.py` 的 `jsonable`）：
- 非有限的 `float` 和 `Decimal`（NaN、±Infinity）一律转成 `null`；
- 列表和元组逐个元素递归转换。

转成 `null` 是保守的选择：JSON 本身没有这几个值；转成字符串会让同一数值列里混进文本，图表和下游处理更容易出错。作业结果用的是同一个函数（`query_response`），所以作业路径也一起修好了。

**测试**：`test_non_finite_numbers_become_null`（6 种取值）；`test_arrays_are_converted_element_by_element`；`test_query_with_nan_and_decimal_arrays_returns_200`（端到端，结果行为 `[[null, [2.5, null]]]`）。

## R4 作业 worker 遇到一次错误就退出

**问题**：`run_forever` 和 `run_once` 没有异常处理。`claim()`、`finish()`、`fail()` 抛出的任何异常都会让进程退出，例如元数据库重启时抛出的 `PoolTimeout` 或 `OperationalError`；而 `docker-compose.yml` 里 worker 是 `restart: "no"`，退出后不会被拉起，之后所有作业都会停在 `queued`。

**复现**：看代码可以确定，没有在 Docker 里实际停库测试。

**修法**（`jobs/worker.py` 的 `run_forever`）：
- 捕获 `Exception`，记录日志后等待一段时间再重试；
- 等待时间从 `poll_s` 开始翻倍，最长 `max_backoff_s`（默认 30 秒），成功一次后恢复为 `poll_s`；
- 出错时已认领的作业，等它的租约（300 秒）到期后会被重新认领；
- `KeyboardInterrupt`、`SystemExit` 不捕获，停止信号照常生效。

`docker-compose.yml` 中 worker 加上了 `restart: unless-stopped`（2026-12-18 确认），兜住重试循环之外的崩溃，例如导入失败或内存耗尽；其他服务仍是 `restart: "no"`。

**测试**：`test_worker_keeps_running_after_meta_errors`（`claim` 连续抛出两次 `OperationalError` 和一次 `RuntimeError`，worker 不退出，第 4 次照常认领）；`test_worker_survives_a_failing_finish`（作业失败后，写失败状态时元数据库也出错，worker 继续下一轮）。

## 只记录、没有修的 5 条

| 审查编号 | 问题 | 不修的原因 |
|---|---|---|
| 5 | guard 放行 `repeat`、`lpad` 等，可构造 GB 级结果，结果没有字节上限 | 内存影响需要数据库验证；修法（限制参数，或按字节截断）会改变 guard 的规则，需要你定 |
| 6 | 排队上限可被并发请求突破 | 需要数据库验证 |
| 7 | 作业租约不续期，超长作业可能执行两次 | 需要数据库验证，概率低 |
| 8 | 数据重新加载时，缓存可能把旧结果存到新版本下 | 需要数据库验证，概率低 |
| 9 | 噪声基线没有检查题量 | 现有报告都是 50 题，结论没有受影响；属于评测口径，等下次做留出集配对比较时再修 |

## 带数据库的完整测试

2026-12-18，在原检出 `D:\AI_projects\data_agent` 切到本分支（提交 `34db3e6`），用本机 PostgreSQL 16 和项目的 `.env` 运行 `pytest`（默认排除 `llm` 标记，不调用模型）：

- **1400 通过，1 跳过，3 未选**；
- 跳过的是 `test_bird_mini.py`，它要求 `DATA_AGENT_BIRD_LOCK` 指向 CI 的合成夹具；
- 未选的 3 项是会调用 DeepSeek 的 `llm` 测试。

第一次运行时 R1 的旧测试失败了一次，原因和改法见 R1 的"测试"。改完后的结果就是上面的数字。跑完后原检出已切回 main。
