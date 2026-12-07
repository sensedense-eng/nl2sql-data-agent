# Paired comparison: Derr-ds-r1 deepseek-flash off [d84d3f97] vs A-ds deepseek-flash off [0538db80]

- items compared: 50 (ex_official)
- **new right, base wrong: 2** — 50, 251
- **new wrong, base right: 0** — -
- both right: 20; both wrong: 28 — 3, 28, 30, 40, 87, 98, 110, 123, 139, 144, 168, 209, 215, 221, 228, 239, 258, 295, 307, 321, 323, 349, 365, 419, 450, 460, 480, 498
- **McNemar exact p = 0.5** (two-sided, 2 discordant items)

Secondary (each run alone, Wilson 95% interval):

| run | correct | rate | 95% CI |
|---|---:|---:|---|
| A-ds deepseek-flash off [0538db80] | 20/50 | 40.0% | 27.6% – 53.8% |
| Derr-ds-r1 deepseek-flash off [d84d3f97] | 22/50 | 44.0% | 31.2% – 57.7% |

Same values, different types (ex_set holds, ex_official fails): base 2 — 3, 168; new 1 — 168. New in this category with the new run: -; no longer in it: 3.

Noise baseline (deepseek-flash, thinking off; the same configuration run repeatedly on the same items, 6 run pairs): items flipping between two runs of one configuration: 4, 4, 2, 2, 3, 1 (min 1, max 4, mean 2.67). This comparison's 2 discordant items are within that range.
