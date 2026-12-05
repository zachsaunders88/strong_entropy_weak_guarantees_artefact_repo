# E10: shared poll-tick leakage, and the per-host firing fix (with E10b)

**Date:** 2026-10-15. **Commands:**
`python3 tests/s3_tick_leakage.py` (shared poll),
`python3 tests/s3_tick_leakage.py --mutation-jitter 7.5` (per-host fix),
`python3 tests/s2_local_state_divergence.py --group E10b` (WS4 trade-off sweep).
**Data:** `s3_tick_leakage.json`, `s3_tick_leakage_per_host.json`,
`s2_local_state_divergence.json` (group E10b).

## Question

Every due host on a controller fires inside the same `poll_once` call, so the
hosts on a replica share one poll process. Does watching some hosts reveal the
timing of another?

## Protocol

The E9 harness: the real `MutationScheduler` on a simulated clock, I = 30 s,
m in {1, 2, 5, 10, 25, 50} hosts per replica, started at independent random
phases (the S4c offset), 10 runs x 2,000 intervals. Target host B.

- **Tick predictor.** The attacker knows B's last mutation and I, and sees the other
  hosts' mutations. At B's deadline d it takes the last visible tick t0 < d and
  aims ±w at the most likely firing time given d - t0 and the U[1.0, 1.5] gap
  distribution (Monte Carlo table). It ignores the hint that the polls in between
  fired nothing, so it is a lower bound.
- **Oracle.** The fraction of B's mutations within 1 ms of a mutation of another
  host on the same replica.
- **Fix rerun.** The same sweep with per-host firing, R = 7.5 s (each host fires
  at last + I + U[0, R]). The poll model no longer applies, so the predictor is
  model-free: centres fitted per 0.1 s bin of d - t0 on half of each run, scored
  on the other half.

## Results: shared poll (deployed v1.1 and v2.0 scheduler)

| m | P(hit) ±100 ms | Oracle | Independent-hosts estimate | Firing clusters after 2,000 intervals |
|---|---|---|---|---|
| 1 | 16.3% (15.7, 16.9) | n/a | n/a | 1 |
| 2 | 16.5% (15.7, 17.3) | 77.3% | 4.2% | 1.0 |
| 5 | 16.6% (16.1, 17.1) | 95.9% | 15.7% | 1.0 |
| 10 | 17.2% (16.1, 18.2) | 95.5% | 31.8% | 1.1 |
| 25 | 18.0% (16.9, 19.0) | 99.7% | 64.0% | 1.1 |
| 50 | 17.6% (16.9, 18.3) | 99.6% | 87.6% | 1.1 |

The tick predictor barely gains (at most +1.7 pp), so the plan's D4 gate (more
than 5 pp at m >= 5) is **not** met. The oracle is far above what independent
hosts would give, because the schedules **coalesce**. Each deadline restarts
from the poll the host fired at, so two hosts that once fire at the same poll
stay together for good. A direct count (5 seeds, m = 25): 14.4 distinct
firing clusters after one interval, 3.8 after 100 intervals (50 minutes), 1.8
after 2,000. So within an hour:

- the S4c start-offset spread between hosts is erased;
- an observer of any one host (a public one, say) learns in real time when every
  other host on that replica mutates (96% coincidence at m = 5);
- the tick predictor gains little only because, once hosts have coalesced, the
  other hosts' ticks are B's own ticks.

**Decision.** The fix was adopted on the oracle and coalescence result, not on
the formal gate, which measured only the tick predictor.

## Results: per-host firing, R = 7.5 s (= I/4)

| m | ±1 ms | ±10 ms | ±100 ms | Oracle | Clusters at end |
|---|---|---|---|---|---|
| 1 | 0.03% | 0.25% | 2.67% (2.46, 2.88) | n/a | 1 |
| 2 | 0.00% | 0.24% | 2.81% (2.37, 3.25) | 0.0% | 2 |
| 5 | 0.04% | 0.16% | 2.64% (2.22, 3.05) | 0.0% | 5 |
| 10 | 0.02% | 0.35% | 2.52% (2.15, 2.90) | 0.1% | 10 |
| 25 | 0.02% | 0.27% | 2.59% (2.23, 2.94) | 0.2% | 25 |
| 50 | 0.04% | 0.26% | 2.73% (2.39, 3.08) | 0.2% | 50 |

Analytic per-host baseline 2w/R: 0.027 / 0.27 / 2.67%. Hosts no longer
coalesce, coincidences are at chance, and the other hosts' ticks give the
attacker nothing (every m within the single-host interval).

## E10b: what jitter costs S2 (WS4)

dead_v2 on the E6 async harness, k = 5, T = 2, next mutation at t + I + U[0, f*I],
quarantine (1 + f) * I. The S3 column is 2w/R at ±100 ms, I = 30 s.

| f = R/I | S3 ±100 ms | n=25 m=1: collision / reuse viol. | n=249 m=1 and m=5: collision | n=25 m=5 (below capacity): collision / failure |
|---|---|---|---|---|
| 0 | 100% | 0 / 0.00% | 0 | 65.3% / 8.6% |
| 0.01 | 66.7% | 0 / 0.00% | 0 | 65.9% / 8.7% |
| 0.05 | 13.3% | 0 / 0.01% | 0 | 66.3% / 8.9% |
| 0.1 | 6.7% | 0 / 0.03% | 0 | 67.1% / 9.3% |
| 0.25 | 2.7% | 0 / 0.05% | 0 | 69.8% / 10.2% |
| 0.5 | 1.3% | 0 / 0.10% | 0 | 74.9% / 11.9% |

The attacker hit rate on addresses is unchanged (4.8 to 4.9% at n = 25, m = 1;
0.45 to 0.46% at n = 249). At or above the capacity bound n >= k(m + T),
jitter costs S2 nothing measurable beyond a slightly longer quarantine. Below
it (n = 25, m = 5: floor(25/5) = 5 < 7), v2.0 collides at every f, because
this harness has no scheduler withdrawal; the jitter adds 10 pp there. The
TM-7 concern that S3 jitter "desynchronises S2 coordination" therefore applies
to the v1.1 slot, not to drifting lanes with a quarantine that covers I + R.

**Default.** R = I/4 (`mutation_jitter_s` unset), quarantine
I + R + 2.5 s + 2 x skew (41 s at I = 30 s). `mutation_jitter_s: 0` restores the
legacy shared poll. `configure_lanes` now refuses a quarantine below the longest
mutation gap.
