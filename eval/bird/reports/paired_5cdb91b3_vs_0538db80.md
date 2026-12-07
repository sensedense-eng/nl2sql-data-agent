# Paired comparison: AV-ds deepseek-flash off [5cdb91b3] vs A-ds deepseek-flash off [0538db80]

- items compared: 50 (ex_official)
- **new right, base wrong: 4** — 50, 98, 251, 295
- **new wrong, base right: 2** — 21, 77
- both right: 18; both wrong: 26 — 3, 28, 30, 40, 87, 110, 123, 139, 144, 168, 209, 215, 221, 228, 239, 258, 307, 321, 323, 349, 365, 419, 450, 460, 480, 498
- **McNemar exact p = 0.6875** (two-sided, 6 discordant items)

Secondary (each run alone, Wilson 95% interval):

| run | correct | rate | 95% CI |
|---|---:|---:|---|
| A-ds deepseek-flash off [0538db80] | 20/50 | 40.0% | 27.6% – 53.8% |
| AV-ds deepseek-flash off [5cdb91b3] | 22/50 | 44.0% | 31.2% – 57.7% |

Noise baseline (deepseek-flash, thinking off; the same configuration run repeatedly on the same items, 6 run pairs): items flipping between two runs of one configuration: 4, 4, 2, 2, 3, 1 (min 1, max 4, mean 2.67). This comparison's 6 discordant items are above that range.
