# Olist 数据注意事项

供第 3 阶段编写语义层（`semantic/olist_tables.yaml`）和术语表（`semantic/glossary.yaml`）时使用。

所有数字都是 2026-12-05 在本地 `olist` 库中以 `agent_hq` 身份实测的结果，复现查询附在每条注意事项下面。数据来源：Kaggle Olist，CC BY-NC-SA 4.0。

---

## 1. `order_reviews`：`review_id` 不唯一，"评价数"必须先定口径

| 指标 | 值 |
|---|---|
| 行数 | 99,224 |
| 不同的 `review_id` 数 | 98,410 |
| 不同的 `order_id` 数 | 98,673 |
| 没有任何评价的订单数 | 768 |

- 同一个 `review_id` 可以对应多个订单（共 814 行重复），同一个订单也可能有多条评价（共 551 行重复）。所以主键是 `(review_id, order_id)`。
- 被多个订单共用的 `review_id` 共 789 个，**每个的各行除 order_id 外完全相同**（评分、标题、内容、两个日期；789/789，2026-12-06 实测），即同一条评价复制到了多个订单上。所以按 `review_id` 去重后不会丢失评分信息。
- **已定口径（2026-12-06，第 3 阶段写入 `glossary.yaml`）**：

  | 术语 | 定义 |
  |---|---|
  | **评价数** | `count(DISTINCT review_id)` |
  | **有评价的订单数** | `count(DISTINCT order_id)` |

  - **禁止**用 `count(*)` 统计评价相关指标（按行数统计会重复计算）。
  - Agent 回答评价相关问题时，必须在结论中说明用的是哪个口径（例如"评价数按 review_id 去重计算"）。
- 平均评分的口径尚未确定（按评价去重后再平均，还是按订单平均），到第 3 阶段写术语表时再定。

```sql
SELECT count(*), count(DISTINCT review_id), count(DISTINCT order_id) FROM olist.order_reviews;
```

## 2. `geolocation`：邮编前缀不唯一，直接关联会让行数膨胀

| 指标 | 值 |
|---|---|
| 行数 | 1,000,163 |
| 不同的邮编前缀数 | 19,015 |
| 单个邮编前缀最多对应的行数 | 1,146 |
| 订单 × 客户 × geolocation 直接按邮编关联后的行数 | 15,083,455（订单本身只有 99,441 条） |
| 客户邮编在 geolocation 中找不到的客户数 | 278 |

- **规则**：任何与 `geolocation` 的关联，都必须先把它按 `geolocation_zip_code_prefix` 聚合成每个邮编一行，再去关联。例如取 `avg(lat)`、`avg(lng)`，或者每个邮编取一个城市和州。
- **已定口径（2026-12-06）**：先把每个邮编前缀聚合成一个点（坐标取平均值），再与订单关联，所以按地区求平均坐标时是**按订单加权**。
- 关联时要用 `LEFT JOIN`，否则会丢掉 278 个邮编不在表中的客户。
- 邮编前缀在上游已经丢掉了前导 0（存为 text，最短 4 位），`customers`、`sellers`、`geolocation` 三张表的格式一致，可以直接比较，但不要补零。
- 坐标中可能有落在巴西境外的异常点。**这一点尚未验证**，第 3 阶段做地图前再实测。
- 金标题中的陷阱题：`trap_geo_zip_fanout`。

```sql
SELECT count(*) FROM olist.orders o JOIN olist.customers c USING (customer_id)
  JOIN olist.geolocation g ON g.geolocation_zip_code_prefix = c.customer_zip_code_prefix;
```

## 3. 类目翻译：有 2 个类目没有英文名，关联翻译表必须用 `LEFT JOIN`

| 指标 | 值 |
|---|---|
| 商品总数 | 32,951 |
| `product_category_name` 为空的商品 | 610 |
| 有类目但没有英文翻译的商品（`pc_gamer`、`portateis_cozinha_e_preparadores_de_alimentos`） | 13 |
| 与翻译表做 INNER JOIN 后剩下的商品数 | 32,328（丢失 623） |
| 订单明细中，商品没有英文类目名的行（包括类目为空的情况） | 1,627 |

- **规则**：`products LEFT JOIN product_category_name_translation`，并显示 `coalesce(英文名, 原类目名, 'unknown')`。
- 因此 `products → translation` 没有建外键。
- 金标题中的陷阱题：`trap_category_translation_left_join`（gold 74 行，naive 71 行）、`g03_top10_categories_by_orders`。

## 4. 其他（导入时确认）

- `customer_id` 是**按订单生成**的，`customers` 和 `orders` 都是 99,441 行。统计"客户数"要用 `count(DISTINCT customer_unique_id)`。
- 字段名保留了上游的拼写错误：`product_name_lenght`、`product_description_lenght`。
- 评论文本中有换行（3,852 个字段），导出或展示时需要注意。
- 时间字段都没有时区（巴西当地时间），类型为 `timestamp`。

## 5. mini 夹具的不变量

CI 使用合成的 `tests/fixtures/olist_mini`。上面每个陷阱依赖的真实数据特征，都写成了夹具的不变量测试（`tests/unit/test_olist_mini.py` 中的 `test_inv_*`），每条注明服务于哪道陷阱题；另有测试要求 `eval/olist_golden.yaml` 中的每道陷阱题都至少被一条不变量覆盖（L39）。不变量要求的是**足以让 naive 写法得出不同答案**的特征，而不只是"表里出现过"：

| 真实数据特征 | 不变量 | 陷阱题 |
|---|---|---|
| 同一订单有多条评价 | 评价行数 > 不同订单数 | trap_review_count_grain |
| 共用 `review_id` 的各行内容一致 | 共用的各行除 order_id 外完全相同，且按 (review_id, 评分) 去重会减少行数 | g09_review_score_distribution |
| 邮编前缀一对多 | 有完全重复的行，且**有订单的**客户邮编对应多行 | trap_geo_zip_fanout |
| 客户邮编不在 geolocation 中 | **有订单的**客户中存在这种邮编 | trap_geo_zip_fanout |
| 无翻译类目和无类目商品 | 两种商品都出现在 `order_items` 中 | trap_category_translation_left_join, g03 |
| 一个订单含同一商品多件 | 存在 (order_id, product_id) 重复的明细行 | g03_top10_categories_by_orders |
| 一个 `customer_unique_id` 对应多个 `customer_id` | 每个 customer_id 只有 1 单，但有人（unique_id）有 ≥ 2 单 | g14_repeat_customers |
