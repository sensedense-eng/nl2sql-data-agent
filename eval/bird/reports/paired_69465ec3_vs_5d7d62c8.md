# Paired comparison: T7-Derr-ret-ds-r3 deepseek-flash off [69465ec3] vs Derr-ds-r3 deepseek-flash off [5d7d62c8]

- items compared: 50 (ex_official)
- **new right, base wrong: 3** — 98, 239, 245
- **new wrong, base right: 1** — 50
- both right: 19; both wrong: 27 — 3, 28, 30, 40, 77, 87, 110, 123, 139, 144, 168, 209, 215, 221, 228, 251, 258, 307, 321, 323, 349, 365, 419, 450, 460, 480, 498
- **McNemar exact p = 0.625** (two-sided, 4 discordant items)

Secondary (each run alone, Wilson 95% interval):

| run | correct | rate | 95% CI |
|---|---:|---:|---|
| Derr-ds-r3 deepseek-flash off [5d7d62c8] | 20/50 | 40.0% | 27.6% – 53.8% |
| T7-Derr-ret-ds-r3 deepseek-flash off [69465ec3] | 22/50 | 44.0% | 31.2% – 57.7% |

Same values, different types (ex_set holds, ex_official fails): base 1 — 168; new 1 — 168. New in this category with the new run: -; no longer in it: -.

Noise baseline (deepseek-flash, thinking off; the same configuration run repeatedly on the same items, 6 run pairs): items flipping between two runs of one configuration: 4, 4, 2, 2, 3, 1 (min 1, max 4, mean 2.67). This comparison's 4 discordant items are within that range.
