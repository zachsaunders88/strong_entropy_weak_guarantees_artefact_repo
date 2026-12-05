# E9: the S3 hit model on the real scheduler

**Date:** 2026-10-15. **Command:** `python3 tests/s3_scheduler_model.py` (10 runs x
10,000 mutations per interval, Python 3.14). **Data:** `s3_scheduler_model.json`.
**Figure:** `figures/fig_s3_delay_density.{pdf,png}`.

## Why

The published DEAD S3 hit rates (camera-ready Table attacker: 0.2 / 2.0 / 20% at
±1 / 10 / 100 ms) apply the uniform window ratio 2w/R with R = interval x 0.5,
taking I = 2 s, so R = 1.0 s. That assumes the jitter range grows with the
mutation interval. The deployed scheduler does not do that: `MutationScheduler._loop`
polls every `get_jitter(1.0, 0.5)`, i.e. U[1.0, 1.5] s whatever the interval,
and `_due` fires a host at the first poll at or after its deadline (last mutation
+ I). The firing delay after the deadline is set by the poll process.

## Model

| I | Delay after deadline | Peak density | P(hit, ±w) | ±1 / 10 / 100 ms |
|---|---|---|---|---|
| 1 s | every poll fires: gap - 1 ~ U[0, 0.5] | 2.0 /s | 4w | 0.40 / 4.0 / 40% |
| 2 s | always the second poll: g1 + g2 - 2, triangular on [0, 1] | 2.0 /s at 0.5 s | 4w - 4w² | 0.40 / 3.96 / 36% |
| 30 s | ~24 polls on: forward recurrence of the poll renewal process, (1 - F(x)) / E[X] | 0.8 /s on [0, 1] | 1.6w | 0.16 / 1.6 / 16% |

## Protocol

A real `MutationScheduler` driven through `poll_once(now)` on a simulated clock,
poll gaps U[1.0, 1.5] from a seeded PRNG (we measure the schedule's shape, not
its entropy), one host, I in {1, 2, 30} s. No DEAD round-trip time is added.
Attacker: knows the host's last mutation time and I, picks the window centre
that maximises hits on a random half of each run's delays, and is scored on the
other half. 95% t-intervals across the 10 runs.

## Results

| I | ±1 ms | ±10 ms | ±100 ms | Delay range (s) |
|---|---|---|---|---|
| 1 s | 0.38% (0.32, 0.44) | 4.02% (3.85, 4.20) | 40.5% (39.9, 41.1) | 0.000 to 0.500 |
| 2 s | 0.36% (0.31, 0.41) | 4.01% (3.79, 4.22) | 36.1% (35.8, 36.4) | 0.001 to 0.996 |
| 30 s | 0.17% (0.12, 0.22) | 1.67% (1.51, 1.83) | 15.9% (15.6, 16.2) | 0.000 to 1.495 |

Every analytic value lies inside its measured interval, and the empirical delay
histograms match the analytic densities (figure).

## Reading

- **The published 20% at ±100 ms is wrong for the setting it names.** At I = 2 s
  the real scheduler gives 36%, not 20%: the jitter range does not scale with the
  interval, and at I = 2 s every mutation lands on the second poll, which
  concentrates the delay around 0.5 s. The ±1 and ±10 ms values happen to be
  close (0.36% and 4.0% against a published 0.2% and 2.0%, which are themselves
  off by a factor of two).
- **At the deployed interval (I = 30 s) the scheduler does better than published:**
  15.9% at ±100 ms and 1.7% at ±10 ms, because the forward-recurrence density is
  flatter (0.8 /s) than any short-interval case.
- The in-text 40% for the 1 s experiment (R = 0.5 s) is confirmed.
- The S3 verdict (partial) stands. What changes is the number and its model: the
  residual hit rate is a property of the poll process, 2w / E[poll gap] at
  realistic intervals, not of the interval.
