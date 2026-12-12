first run: complete; commit a768970; usage {'calls': 315, 'prompt_tokens': 497901, 'cached_tokens': 424548, 'output_tokens': 29045, 'thoughts_tokens': 0, 'cost_usd': 0.029704, 'max_call_usd': 0.000835, 'offpeak_calls': 315}

revised item: complete; commit da832cc; usage {'calls': 15, 'prompt_tokens': 31011, 'cached_tokens': 26112, 'output_tokens': 2926, 'thoughts_tokens': 0, 'cost_usd': 0.002569, 'max_call_usd': 0.000585, 'offpeak_calls': 15}

present v4 / v5: complete; commit da832cc; usage {'calls': 90, 'prompt_tokens': 36585, 'cached_tokens': 19072, 'output_tokens': 6229, 'thoughts_tokens': 0, 'cost_usd': 0.006422, 'max_call_usd': 0.000261, 'offpeak_calls': 90}

cost of the first run by configuration: A $0.00440, A+glossary $0.00432, A+glossary-text $0.00503, A+values $0.00436, D-all $0.00441

## Original 15 questions

### Scores

| config | lenient r1/r2/r3 (mean) | strict r1/r2/r3 (mean) | lenient, first row order rule r1/r2/r3 (mean) | error types (all rounds) | repairs |
|---|---|---|---|---|---|
| A | 6/6/6 (6.00) | 5/5/5 (5.00) | 6/6/6 (6.00) | {'logic': 27, 'format': 3, 'right': 15} | 0 |
| A+glossary | 14/14/14 (14.00) | 14/14/14 (14.00) | 12/12/12 (12.00) | {'right': 42, 'logic': 3} | 0 |
| A+glossary-text | 14/14/14 (14.00) | 14/14/14 (14.00) | 12/12/12 (12.00) | {'right': 42, 'logic': 3} | 0 |
| A+values | 6/7/7 (6.67) | 4/4/5 (4.33) | 6/7/7 (6.67) | {'logic': 24, 'format': 7, 'right': 13, 'output_form': 1} | 0 |
| D-all | 6/6/6 (6.00) | 5/5/5 (5.00) | 6/6/6 (6.00) | {'logic': 27, 'format': 3, 'right': 15} | 0 |

### Noise and paired comparison, lenient

| config | flips between its own rounds (1-2, 1-3, 2-3) | questions that ever flipped |
|---|---|---|
| A | [0, 0, 0] | - |
| A+glossary | [0, 0, 0] | - |
| A+glossary-text | [0, 0, 0] | - |
| A+values | [1, 1, 0] | f3_geo_state_location |
| D-all | [0, 0, 0] | - |

| pair | per round (gained/lost) | majority | McNemar p | gained | lost |
|---|---|---|---|---|---|
| A+glossary vs A | +8/-0, +8/-0, +8/-0 | +8/-0 | 0.0078 | f3_category_sales, f3_geo_state_location, f3_gmv_2018h1, f3_late_rate_by_state, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+glossary-text vs A | +8/-0, +8/-0, +8/-0 | +8/-0 | 0.0078 | f3_category_sales, f3_geo_state_location, f3_gmv_2018h1, f3_late_rate_by_state, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+values vs A | +0/-0, +1/-0, +1/-0 | +1/-0 | 1.0 | f3_geo_state_location | - |
| D-all vs A | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |
| A+glossary vs A+glossary-text | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |

### Noise and paired comparison, strict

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

### Noise and paired comparison, lenient, first row order rule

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

### Per question (rounds 1-3)

| question | A | A+glossary | A+glossary-text | A+values | D-all |
|---|---|---|---|---|---|
| f3_category_sales | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_delivery_days | 格式 | ✓ | ✓ | 格式 | 格式 |
| f3_geo_state_location | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 · 格式 · 格式 | 口径/逻辑 |
| f3_gmv_2018h1 | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_late_rate_by_state | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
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

## With f3_late_vs_score replaced by its revised version (question and glossary changed after the results)

### Scores

| config | lenient r1/r2/r3 (mean) | strict r1/r2/r3 (mean) | lenient, first row order rule r1/r2/r3 (mean) | error types (all rounds) | repairs |
|---|---|---|---|---|---|
| A | 6/6/6 (6.00) | 5/5/5 (5.00) | 6/6/6 (6.00) | {'logic': 27, 'format': 3, 'right': 15} | 0 |
| A+glossary | 15/15/15 (15.00) | 15/15/15 (15.00) | 13/13/13 (13.00) | {'right': 45} | 0 |
| A+glossary-text | 15/15/15 (15.00) | 15/15/15 (15.00) | 13/13/13 (13.00) | {'right': 45} | 0 |
| A+values | 6/7/7 (6.67) | 4/4/5 (4.33) | 6/7/7 (6.67) | {'logic': 24, 'format': 7, 'right': 13, 'output_form': 1} | 0 |
| D-all | 6/6/6 (6.00) | 5/5/5 (5.00) | 6/6/6 (6.00) | {'logic': 27, 'format': 3, 'right': 15} | 0 |

### Noise and paired comparison, lenient

| config | flips between its own rounds (1-2, 1-3, 2-3) | questions that ever flipped |
|---|---|---|
| A | [0, 0, 0] | - |
| A+glossary | [0, 0, 0] | - |
| A+glossary-text | [0, 0, 0] | - |
| A+values | [1, 1, 0] | f3_geo_state_location |
| D-all | [0, 0, 0] | - |

| pair | per round (gained/lost) | majority | McNemar p | gained | lost |
|---|---|---|---|---|---|
| A+glossary vs A | +9/-0, +9/-0, +9/-0 | +9/-0 | 0.0039 | f3_category_sales, f3_geo_state_location, f3_gmv_2018h1, f3_late_rate_by_state, f3_late_vs_score, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+glossary-text vs A | +9/-0, +9/-0, +9/-0 | +9/-0 | 0.0039 | f3_category_sales, f3_geo_state_location, f3_gmv_2018h1, f3_late_rate_by_state, f3_late_vs_score, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+values vs A | +0/-0, +1/-0, +1/-0 | +1/-0 | 1.0 | f3_geo_state_location | - |
| D-all vs A | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |
| A+glossary vs A+glossary-text | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |

### Noise and paired comparison, strict

| config | flips between its own rounds (1-2, 1-3, 2-3) | questions that ever flipped |
|---|---|---|
| A | [0, 0, 0] | - |
| A+glossary | [0, 0, 0] | - |
| A+glossary-text | [0, 0, 0] | - |
| A+values | [0, 1, 1] | f3_monthly_orders_2017 |
| D-all | [0, 0, 0] | - |

| pair | per round (gained/lost) | majority | McNemar p | gained | lost |
|---|---|---|---|---|---|
| A+glossary vs A | +10/-0, +10/-0, +10/-0 | +10/-0 | 0.002 | f3_category_sales, f3_delivery_days, f3_geo_state_location, f3_gmv_2018h1, f3_late_rate_by_state, f3_late_vs_score, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+glossary-text vs A | +10/-0, +10/-0, +10/-0 | +10/-0 | 0.002 | f3_category_sales, f3_delivery_days, f3_geo_state_location, f3_gmv_2018h1, f3_late_rate_by_state, f3_late_vs_score, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+values vs A | +0/-1, +0/-1, +0/-0 | +0/-1 | 1.0 | - | f3_monthly_orders_2017 |
| D-all vs A | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |
| A+glossary vs A+glossary-text | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |

### Noise and paired comparison, lenient, first row order rule

| config | flips between its own rounds (1-2, 1-3, 2-3) | questions that ever flipped |
|---|---|---|
| A | [0, 0, 0] | - |
| A+glossary | [0, 0, 0] | - |
| A+glossary-text | [0, 0, 0] | - |
| A+values | [1, 1, 0] | f3_geo_state_location |
| D-all | [0, 0, 0] | - |

| pair | per round (gained/lost) | majority | McNemar p | gained | lost |
|---|---|---|---|---|---|
| A+glossary vs A | +7/-0, +7/-0, +7/-0 | +7/-0 | 0.0156 | f3_category_sales, f3_gmv_2018h1, f3_late_vs_score, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+glossary-text vs A | +7/-0, +7/-0, +7/-0 | +7/-0 | 0.0156 | f3_category_sales, f3_gmv_2018h1, f3_late_vs_score, f3_score_distribution, f3_sp_avg_ticket, f3_top10_categories, f3_top5_sellers | - |
| A+values vs A | +0/-0, +1/-0, +1/-0 | +1/-0 | 1.0 | f3_geo_state_location | - |
| D-all vs A | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |
| A+glossary vs A+glossary-text | +0/-0, +0/-0, +0/-0 | +0/-0 | 1.0 | - | - |

### Per question (rounds 1-3)

| question | A | A+glossary | A+glossary-text | A+values | D-all |
|---|---|---|---|---|---|
| f3_category_sales | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_delivery_days | 格式 | ✓ | ✓ | 格式 | 格式 |
| f3_geo_state_location | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 · 格式 · 格式 | 口径/逻辑 |
| f3_gmv_2018h1 | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_late_rate_by_state | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_late_vs_score | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_monthly_orders_2017 | ✓ | ✓ | ✓ | 格式 · 格式 · ✓ | ✓ |
| f3_orders_with_review | ✓ | ✓ | ✓ | ✓ | ✓ |
| f3_repeat_customers | ✓ | ✓ | ✓ | ✓ | ✓ |
| f3_rj_top10_cities | ✓ | ✓ | ✓ | ✓ | ✓ |
| f3_score_distribution | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_sp_avg_ticket | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |
| f3_sp_quarterly_2018 | ✓ | ✓ | ✓ | ✓ | ✓ |
| f3_top10_categories | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 · 口径/逻辑 · 形式(extra_columns) | 口径/逻辑 |
| f3_top5_sellers | 口径/逻辑 | ✓ | ✓ | 口径/逻辑 | 口径/逻辑 |

## Conclusions on the gold results, first run

| version | conclusions | by LLM | template (reason) | replies blocked by its own check | replies blocked by the current check | regional: sentences stating the scope | regional: replies giving the scope as a reason | cost $ |
|---|---|---|---|---|---|---|---|---|
| present-v2 | 45 | 37 | {'numcheck': 8} | 8 | 0 | {1: 3, 2: 6} | 5 | 0.00345 |
| present-v4 | 45 | 41 | {'numcheck': 4} | 4 | 0 | {1: 7, 2: 2} | 9 | 0.00372 |

## Conclusions on the gold results, after the present-v5 changes

| version | conclusions | by LLM | template (reason) | replies blocked by its own check | replies blocked by the current check | regional: sentences stating the scope | regional: replies giving the scope as a reason | cost $ |
|---|---|---|---|---|---|---|---|---|
| present-v4 | 45 | 42 | {'numcheck': 3} | 3 | 0 | {1: 7, 2: 2} | 7 | 0.00322 |
| present-v5 | 45 | 45 | {} | 0 | 0 | {1: 8, 2: 1} | 0 | 0.00320 |

