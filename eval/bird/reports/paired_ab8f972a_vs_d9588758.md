# Paired comparison: AV-ds-r3 deepseek-flash off [ab8f972a] vs A-ds-r3 deepseek-flash off [d9588758]

- items compared: 50 (ex_official)
- **new right, base wrong: 0** — -
- **new wrong, base right: 3** — 21, 50, 464
- both right: 19; both wrong: 28 — 3, 28, 30, 40, 77, 87, 98, 110, 123, 139, 144, 168, 209, 215, 221, 228, 239, 258, 307, 321, 323, 349, 365, 419, 450, 460, 480, 498
- **McNemar exact p = 0.25** (two-sided, 3 discordant items)

Secondary (each run alone, Wilson 95% interval):

| run | correct | rate | 95% CI |
|---|---:|---:|---|
| A-ds-r3 deepseek-flash off [d9588758] | 22/50 | 44.0% | 31.2% – 57.7% |
| AV-ds-r3 deepseek-flash off [ab8f972a] | 19/50 | 38.0% | 25.9% – 51.8% |

Noise baseline (deepseek-flash, thinking off; the same configuration run repeatedly on the same items, 6 run pairs): items flipping between two runs of one configuration: 4, 4, 2, 2, 3, 1 (min 1, max 4, mean 2.67). This comparison's 3 discordant items are within that range.
