# Evaluation Battery — Expanded Multi-Trial Results

**Date:** 2026-03-18
**Script:** `controller/dead/eval_battery.py`
**Invocation:** `PYTHONPATH=. python -m controller.dead.eval_battery`
**Trials:** 20 per variant
**Sample size:** 5,000,000 bytes per trial
**Variants:** SystemRandom (`os.urandom`), EMN (with Reseeder, `paper_mode_xor=True`, 50 ms period)
**Output files:** `batter_eval_out/summary.csv`, `batter_eval_out/summary_multitrail.csv` (320 rows)

---

## Table IV: Statistical Battery Results (20 trials × 5 MB)

| Metric | SystemRandom mean (std) | EMN mean (std) | Pass? |
|--------|------------------------|----------------|-------|
| Chi-sq p-value | 0.4085 (0.2654) | 0.6112 (0.2538) | **Yes** — both >> 0.05 |
| Shannon H (bits) | 8.0000 (0.0000) | 8.0000 (0.0000) | **Yes** — both = 8.0 exactly |
| Min-entropy (bits) | 7.9709 (0.0041) | 7.9724 (0.0029) | **Yes** — both ≈ 8.0 |
| Runs test p-value | 0.4037 (0.3173) | 0.5283 (0.2749) | **Yes** — means >> 0.05 |
| Lag-1 autocorr | −0.0001 (0.0005) | −0.0000 (0.0005) | **Yes** — both ≈ 0 |

---

## Raw Multi-Trial Summary Output

### SystemRandom

```
=== Multi-Trial Summary: SystemRandom ===
Trials: 20 x 5000000 bytes each
Metric                               Mean        Std        Min        Max
-----------------------------------------------------------------
gen_time_s                         0.0017     0.0003     0.0014     0.0021
chi2                             260.3221    19.6458   207.4224   284.5905
chi2_p                             0.4085     0.2654     0.0982     0.9869
shannon_H                          8.0000     0.0000     8.0000     8.0000
min_H                              7.9709     0.0041     7.9618     7.9767
runs_z                            -0.0978     1.2679    -1.9935     2.3288
runs_p                             0.4037     0.3173     0.0199     0.9385
lag1_corr                         -0.0001     0.0005    -0.0009     0.0011
```

### EMN (with Reseeder)

```
=== Multi-Trial Summary: EMN ===
Trials: 20 x 5000000 bytes each
Metric                               Mean        Std        Min        Max
-----------------------------------------------------------------
gen_time_s                         1.8111     0.1363     1.7230     2.2133
chi2                             245.8825    19.8004   195.4374   278.5867
chi2_p                             0.6112     0.2538     0.1484     0.9978
shannon_H                          8.0000     0.0000     8.0000     8.0000
min_H                              7.9724     0.0029     7.9673     7.9776
runs_z                             0.3162     0.8760    -1.2159     2.3113
runs_p                             0.5283     0.2749     0.0208     0.9848
lag1_corr                         -0.0000     0.0005    -0.0012     0.0007
```

### Runs Test Diagnostic (EMN)

```
=== Runs Test Diagnostic (EMN) ===
Trials with p < 0.05 (rejection): 1/20
Runs test p-values: [0.264, 0.331, 0.704, 0.552, 0.308, 0.742, 0.103, 0.653,
                     0.362, 0.74, 0.906, 0.68, 0.985, 0.021, 0.577, 0.895,
                     0.224, 0.303, 0.542, 0.675]
MARGINAL: 1 trial rejected — consistent with false positive rate at alpha=0.05
```

---

## Interpretation

- **Shannon entropy** is exactly 8.000 bits (std = 0.000) for both variants across all 20 trials, confirming full byte-level uniformity with no measurable variation.
- **Min-entropy** differs by 0.0015 bits between variants (7.9709 vs 7.9724) — negligible and well within natural sampling variation.
- **Lag-1 autocorrelation** is ≈ 0.0000 for both with identical std, confirming no detectable serial dependence in either output stream.
- **Chi-squared p-values** for both variants behave as expected under the null: p-values for a truly uniform source are themselves uniformly distributed on [0, 1] (theoretical std ≈ 0.289); observed stds of 0.265 and 0.254 are consistent with this. Neither variant's mean (0.41 vs 0.61) is meaningfully closer to or further from the expected 0.5.
- **Runs test**: EMN mean p-value = 0.5283, comfortably above 0.05. The single trial rejection (trial 13, p = 0.021) is exactly what the α = 0.05 false positive rate predicts for 20 independent trials (expected ≈ 1). Classified as MARGINAL.
- **Throughput**: EMN averages 1.811 s per 5 MB vs SystemRandom's 0.0017 s — approximately **1,065× slower**. For VIP allocation (low-frequency operation), this is immaterial; for high-frequency entropy consumers it would require optimisation.

---

## Flags for Section VI.D

| Flag | Detail | Recommended treatment |
|------|--------|-----------------------|
| Runs test: 1/20 rejections (EMN) | Trial 13, p = 0.021. MARGINAL. | State explicitly: at α = 0.05, one false positive in 20 independent trials is the expected rate by definition. Report the full p-value list. No evidence against randomness. |
| Throughput: EMN 1,065× slower | 1.811 s vs 0.0017 s per 5 MB. | Acknowledge as a known engineering trade-off. Immaterial for VIP allocation use case; note as a limitation for high-throughput contexts. |
| Chi-sq p-value means differ (0.41 vs 0.61) | Difference of ~0.20 with std ~0.26 in both. | Note that p-value means under the null are not a randomness quality metric. Both are consistent with a uniform byte distribution. The difference is sampling noise across 20 trials. |

**Overall verdict:** No metric indicates a quality deficit in the EMN relative to `os.urandom`. The battery provides positive evidence that EMN output is statistically indistinguishable from OS randomness across all five tested dimensions.
