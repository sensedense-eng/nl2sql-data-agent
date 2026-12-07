# Paired comparison: T7-Derr-ret-ds-r2 deepseek-flash off [1b1043b4] vs Derr-ds-r2 deepseek-flash off [6daceca7]

- items compared: 50 (ex_official)
- **new right, base wrong: 1** — 464
- **new wrong, base right: 2** — 50, 221
- both right: 20; both wrong: 27 — 3, 28, 30, 40, 77, 87, 98, 110, 123, 139, 144, 168, 209, 215, 228, 239, 258, 307, 321, 323, 349, 365, 419, 450, 460, 480, 498
- **McNemar exact p = 1.0** (two-sided, 3 discordant items)

Secondary (each run alone, Wilson 95% interval):

| run | correct | rate | 95% CI |
|---|---:|---:|---|
| Derr-ds-r2 deepseek-flash off [6daceca7] | 22/50 | 44.0% | 31.2% – 57.7% |
| T7-Derr-ret-ds-r2 deepseek-flash off [1b1043b4] | 21/50 | 42.0% | 29.4% – 55.8% |

Same values, different types (ex_set holds, ex_official fails): base 1 — 168; new 1 — 168. New in this category with the new run: -; no longer in it: -.

Noise baseline (deepseek-flash, thinking off; the same configuration run repeatedly on the same items, 6 run pairs): items flipping between two runs of one configuration: 4, 4, 2, 2, 3, 1 (min 1, max 4, mean 2.67). This comparison's 3 discordant items are within that range.
