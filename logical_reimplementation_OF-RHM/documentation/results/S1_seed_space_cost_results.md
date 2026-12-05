# E11: S1 seed-space cost (the S1 row of CLO-4)

**Date:** 2026-10-15. **Command:** `python3 tests/s1_seed_space_cost.py` (2 repeats,
7 workers, Python 3.14, Apple silicon laptop). **Data:** `s1_seed_space_cost.json`.

## Why

S1 is closed: a CSPRNG suffices, and since PEP 524 `os.urandom` blocks until the
kernel pool is initialised, so DEAD's own boot seeding is safe. The camera-ready
reported one weak seed, `int(time.time())` within ±60 s (121 candidates). This
table turns S1 into a cost statement over the weak seeds a controller is
realistically started with.

## Protocol

Victim: `WeakBootProvider(seed)` places 5 hosts on a /24 (as
`attacker_metrics.analyse_s1`). Per-candidate cost was measured two ways:
the faithful replay (`VIPPool` + `WeakBootProvider` + `assign_initial_vip`)
and the replay an attacker would write (`random.Random(seed)` and the same
choice sequence). The two predicted identically on 2,000 random seeds in
both repeats. Every source up to 10^7 candidates was searched exhaustively
with the attacker replay; larger spaces are extrapolated from the measured
per-candidate cost.

## Results

Per-candidate cost: faithful replay 132 to 138 µs; attacker replay 10.1 µs
(both repeats within 0.7%).

| Seed source | Candidates | log2 | Exhaust, 1 core | Exhaust, 64 cores | Recovered | Observed addresses for a unique match |
|---|---|---|---|---|---|---|
| `int(time.time())`, ±60 s | 121 | 6.9 | 1.2 ms | < 0.1 ms | yes | 1 |
| milliseconds, ±60 s | 1.2 x 10^5 | 16.9 | 1.2 s | 19 ms | yes | 3 |
| PID, `pid_max` 32,768 | 3.3 x 10^4 | 15.0 | 0.33 s | 5 ms | yes | 3 |
| PID, systemd `pid_max` 4,194,304 | 4.2 x 10^6 | 22.0 | 42 s | 0.66 s | yes | 3 |
| `time ^ pid` (C idiom), ±60 s | 3.3 x 10^4 distinct | 15.0 | 0.33 s | 5 ms | yes | 3 |
| nanoseconds, ±60 s | 1.2 x 10^11 | 36.8 | 14 days | 5.3 h | extrapolated | 3 (expected) |
| `os.urandom(32)` | 2^256 | 256 | 3.7 x 10^64 years | 5.8 x 10^62 years | infeasible | n/a |

False matches by observed addresses for the largest exhaustive space (4.2 x 10^6):
about 16,500 after one, 58 to 77 after two, and only the true seed after three.

## Reading

- Every exhaustively searched source was recovered in under a minute on one core.
  The only weak source that is not instant is a nanosecond timestamp, and even
  that falls within an afternoon on 64 cores.
- Combining two weak sources by XOR buys nothing: `time ^ pid` with a ±60 s
  window has exactly 2^15 distinct values, because the PID only reaches the low
  15 bits and the window rarely crosses a 2^15 boundary.
- Three observed addresses on a /24 identify the seed for every source up to
  2^22 candidates (expected false matches at three: N / (254 x 253 x 252)).
- The cost scales with candidates times 10 µs; only a seed of cryptographic size
  takes S1 out of reach, which is what a CSPRNG (or DEAD) provides.
