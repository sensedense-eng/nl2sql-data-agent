status: complete; commit a768970; usage {'calls': 315, 'prompt_tokens': 497901, 'cached_tokens': 424548, 'output_tokens': 29045, 'thoughts_tokens': 0, 'cost_usd': 0.029704, 'max_call_usd': 0.000835, 'offpeak_calls': 315}

## Scores

| config | lenient r1/r2/r3 (mean) | strict r1/r2/r3 (mean) | order ignored r1/r2/r3 (mean) | error types (all rounds) | repairs | cost $ |
|---|---|---|---|---|---|---|
| A | 6/6/6 (6.00) | 5/5/5 (5.00) | 6/6/6 (6.00) | {'logic': 27, 'format': 3, 'right': 15} | 0 | 0.00440 |
| A+glossary | 12/12/12 (12.00) | 14/14/14 (14.00) | 14/14/14 (14.00) | {'right': 36, 'output_form': 6, 'logic': 3} | 0 | 0.00432 |
| A+glossary-text | 12/12/12 (12.00) | 14/14/14 (14.00) | 14/14/14 (14.00) | {'right': 36, 'output_form': 6, 'logic': 3} | 0 | 0.00503 |
| A+values | 6/7/7 (6.67) | 4/4/5 (4.33) | 6/7/7 (6.67) | {'logic': 24, 'format': 7, 'right': 13, 'output_form': 1} | 0 | 0.00436 |
| D-all | 6/6/6 (6.00) | 5/5/5 (5.00) | 6/6/6 (6.00) | {'logic': 27, 'format': 3, 'right': 15} | 0 | 0.00441 |

## Noise and paired comparison, lenient

| config | flips between its own rounds (1-2, 1-3, 2-3) | questions that ever flipped |
|---|---|---|
| A | [0, 0, 0] | - |
| A+glossary | [0, 0, 0] | - |
| A+glossary-text | [0, 0, 0] | - |
| A+values | [1, 1, 0] | f3_geo_state_location |
| D-all | [0, 0, 0] | - |

| pair | per round (gained/lost) | majority | McNemar p | gained | lost |
|---|---|---|---|---|---|
| A+glossary vs A | +6/-0, +6/-0, +6/-0 | +6/-0 | 0.0312 | f3_category_sales, f3_gmv_2018h1, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+glossary-text vs A | +6/-0, +6/-0, +6/-0 | +6/-0 | 0.0312 | f3_category_sales, f3_gmv_2018h1, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+values vs A | +0/-0, +1/-0, +1/-0 | +1/-0 | 1.0 | f3_geo_state_location | - |
| D-all vs A | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |
| A+glossary vs A+glossary-text | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |

## Noise and paired comparison, strict

| config | flips between its own rounds (1-2, 1-3, 2-3) | questions that ever flipped |
|---|---|---|
| A | [0, 0, 0] | - |
| A+glossary | [0, 0, 0] | - |
| A+glossary-text | [0, 0, 0] | - |
| A+values | [0, 1, 1] | f3_monthly_orders_2017 |
| D-all | [0, 0, 0] | - |

| pair | per round (gained/lost) | majority | McNemar p | gained | lost |
|---|---|---|---|---|---|
| A+glossary vs A | +9/-0, +9/-0, +9/-0 | +9/-0 | 0.0039 | f3_category_sales, f3_delivery_days, f3_geo_state_location, f3_gmv_2018h1, f3_late_rate_by_state, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+glossary-text vs A | +9/-0, +9/-0, +9/-0 | +9/-0 | 0.0039 | f3_category_sales, f3_delivery_days, f3_geo_state_location, f3_gmv_2018h1, f3_late_rate_by_state, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+values vs A | +0/-1, +0/-1, +0/-0 | +0/-1 | 1.0 | - | f3_monthly_orders_2017 |
| D-all vs A | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |
| A+glossary vs A+glossary-text | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |

## Per question (rounds 1-3)

| question | A | A+glossary | A+glossary-text | A+values | D-all |
|---|---|---|---|---|---|
| f3_category_sales | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_delivery_days | 格式 | ✓ | ✓ | 格式 | 格式 |
| f3_geo_state_location | 口径/逻辑 | 形式(row_order) | 形式(row_order) | 口径/逻辑 · 格式 · 格式 | 口径/逻辑 |
| f3_gmv_2018h1 | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_late_rate_by_state | 口径/逻辑 | 形式(row_order) | 形式(row_order) | 口径/逻辑 | 口径/逻辑 |
| f3_late_vs_score | 口径/逻辑 | 口径/逻辑 | 口径/逻辑 | 口径/逻辑 | 口径/逻辑 |
| f3_monthly_orders_2017 | ✓ | ✓ | ✓ | 格式 · 格式 · ✓ | ✓ |
| f3_orders_with_review | ✓ | ✓ | ✓ | ✓ | ✓ |
| f3_repeat_customers | ✓ | ✓ | ✓ | ✓ | ✓ |
| f3_rj_top10_cities | ✓ | ✓ | ✓ | ✓ | ✓ |
| f3_score_distribution | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_sp_avg_ticket | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_sp_quarterly_2018 | ✓ | ✓ | ✓ | ✓ | ✓ |
| f3_top10_categories | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 · 口径/逻辑 · 形式(extra_columns) | 口径/逻辑 |
| f3_top5_sellers | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |

## Conclusion wordings on the gold results

| version | conclusions | by LLM | template (reason) | replies passing check v2 | replies passing current check | regional: sentences stating the scope | cost $ |
|---|---|---|---|---|---|---|---|
| present-v2 | 45 | 37 | {'numcheck': 8} | 37/45 | 41/45 | {1: 3, 2: 6} | 0.00345 |
| present-v4 | 45 | 41 | {'numcheck': 4} | 35/45 | 41/45 | {1: 7, 2: 2} | 0.00372 |

