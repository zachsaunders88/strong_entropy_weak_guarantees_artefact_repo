# S2 on the port axis, over mutation-space size, and over replica count (E20 to E22)

**Date:** 2026-10-19. **Boxes:** EV-5 (port axis under persistent state), EV-19 (generalisation over mutation-space size), EV-4 (scaling figure). **Data:** groups E20, E21, E22 of `s2_local_state_divergence.json`; equivalence in `s2_axis_equivalence.json`. **Figures:** `figures/fig_s2_mutation_space.pdf`, `figures/fig_s2_scaling.pdf` (copies in the journal `figures/`).

Commands:
```
python3 tests/s2_local_state_divergence.py --group E20     # 53 s
python3 tests/s2_local_state_divergence.py --group E21     # 28 min (port-scale pools)
python3 tests/s2_local_state_divergence.py --group E22     # 6 s
python3 tests/compare_axes.py                              # TOST, plus a 50-run recheck
python3 tests/plot_s2_mutation_space.py
python3 tests/plot_s2_scaling.py
```

## Why

The published port-axis replication (CLO-6, `S2_port_axis_results.md`) ran in the reset, lockstep harness, so its DEAD v1.1 zeros carry the same qualifier as the IP axis (EV-3). EV-5 asks for the port axis under persistent replica-local state and asynchronous timing, for v1.1 and v2.0. EV-19 asks that the port result test a prediction instead of serving as a second case study: one collision expression over mutation-space size, instantiated at IP and port scale. EV-4 restores the k-sweep figure cut from the camera-ready, which was produced by an unseeded script that stored no data.

## Protocol

The harness and statistics are those of E1 to E6 (10 runs, 1,000 steps or intervals, 95% t-intervals across runs; collision is the fraction of steps, or of time, with an address held twice). The port axis enters only through the candidate list: `pool_of(n, "port")` gives ports from 49157 (the published window 49152-49165 with its first five ports reserved, so n = 9 is 49157-49165), and windows larger than the IANA dynamic range use the Linux default ephemeral range 32768-60999 (n = 28,232). Every pool is built through `VIPPool.from_candidates`, so both axes run the same selection and coordination code.

- **E20** (123 configurations): the E1 reset control, the E2 (lockstep) and E3 (asynchronous) regimes for uncoordinated and v1.1, and v2.0 at the controller default (one key per interval, swap rate at the mixing floor) over the same regimes. Each row pairs with the IP row of the same configuration.
- **E21** (65): the E5/E6 pool-size sweep (n = 9 to 249) on ports, plus n = 1,024, 4,096, 16,379 and 28,232 for uncoordinated (5,000 intervals per run, since the expected rate is about k(k-1)/2n) and v2.0. v1.1 is left out at port scale: it shuffles the whole candidate list per draw, and its gap to uncoordinated is already established from 9 to 249.
- **E22** (30): k = 2 to 7 at n = 9, in the published harness (lockstep, reset before each draw, static key) for uncoordinated and v1.1, and in the deployed regime (persistent state, asynchronous, T = 2, one key per interval) for uncoordinated, v1.1 and v2.0.
- **Equivalence** (`compare_axes.py`): two one-sided tests at the published margin of 5 pp, 5% level, on the collision rate; standard errors recovered from the run intervals, Welch degrees of freedom. Pairs that fail with 10 runs are rerun on both axes with 50.

The new configurations add keys (`axis`, `steps_factor`) that the earlier groups do not have, so the earlier groups' seeds are unchanged; after the three runs every earlier group in the JSON is byte-identical to before.

## Results

### The port axis matches the IP axis (EV-5)

**167 of 178 paired configurations are equivalent within 5 pp** (165 with 10 runs, two more after the 50-run recheck). That covers every uncoordinated configuration, every v1.1 configuration with a rotating key (per interval or every 15), every v2.0 configuration, the reset control, and all 57 sweep pairs of E21.

| n | Uncoordinated, IP | Uncoordinated, port | v1.1, IP | v1.1, port | v2.0, port |
|---|---|---|---|---|---|
| 9 | 74.29% (73.43, 75.15) | 74.60% (73.77, 75.42) | 61.92% (61.15, 62.69) | 61.51% (60.95, 62.07) | 1.82% (1.65, 1.99) |
| 25 | 34.44% (33.85, 35.04) | 34.32% (33.52, 35.12) | 25.52% (24.63, 26.42) | 25.76% (24.73, 26.79) | 0 |
| 249 | 3.80% (3.29, 4.30) | 4.00% (3.53, 4.47) | 2.62% (2.29, 2.95) | 3.00% (2.82, 3.17) | 0 |

(Asynchronous, k = 5, m = 1, T = 2, one key per interval.) The reset control reproduces the published 0% on ports. Under persistent state v1.1 collides on ports exactly as on IPs, and v2.0 holds zero above the capacity bound on both: exactly zero from n = 25 on ports and n = 20 on IPs, at most 0.03% between 15 and 20 on either.

The 11 pairs not shown equivalent are all v1.1 with a **static** key. With one key for the whole run, each run's outcome is close to all-or-nothing (10-run intervals of +-30 pp; still +-5 to 15 pp at 50 runs), so a t-based test cannot show equivalence at 5 pp in either direction. The differences have no consistent sign (port lower in 8, higher in 3), one of eleven 90% intervals excludes zero (n = 249, m = 1, T = 10, lockstep: port 1.5%, IP 6.0%), which is what eleven comparisons give by chance, and the two axes differ only in the candidate labels a uniformly random key shuffles. No result the paper reports uses a static key.

### One expression over mutation-space size (EV-19)

Uncoordinated replicas follow P(n, k) = 1 - n! / ((n-k)! n^k), about k(k-1)/2n for n >> k, on both axes from n = 9 to the ephemeral range:

| n (port) | Measured | P(n, 5) |
|---|---|---|
| 1,024 | 0.97% (0.87, 1.08) | 0.973% |
| 4,096 | 0.27% (0.22, 0.32) | 0.244% |
| 16,379 | 0.06% (0.04, 0.08) | 0.061% |
| 28,232 | 0.02% (0.01, 0.04) | 0.035% |

The prediction lies inside every interval. A larger mutation space lowers the per-draw rate by 1/n; it does not change the coordination failure (v1.1 stays at 66 to 83% of uncoordinated across 9 to 249 on both axes) or the remedy (v2.0 is zero above the bound on both). The figure puts both axes on the one curve, with the /24, the IANA dynamic range, the Linux ephemeral range and a /16 marked.

### Replica count at n = 9 (EV-4)

| k | Uncoordinated (published harness) | P(9, k) | v1.1 (published) | Uncoordinated (deployed) | v1.1 (deployed) | v2.0 (deployed) |
|---|---|---|---|---|---|---|
| 2 | 11.14% | 11.1% | 0 | 11.31% | 7.59% | 0 |
| 3 | 30.75% | 30.9% | 0 | 30.65% | 23.33% | 0.01% |
| 4 | 54.41% | 54.9% | 0 | 53.44% | 42.48% | 0.14% |
| 5 | 73.61% | 74.4% | 0 | 74.64% | 62.50% | 2.22% |
| 6 | 88.98% | 89.0% | 0 | 88.46% | 78.43% | 5.81% |
| 7 | 96.29% | 96.3% | 0 | 96.49% | 90.62% | 9.25% |

The published-harness rows reproduce SUP-2B, now seeded and stored. In the deployed regime v1.1 sits at 66 to 94% of the uncoordinated rate at every k. v2.0 is zero while k <= n/(m+T) = 3 and rises once k exceeds it, because a pool of nine cannot hold k disjoint lanes of m+T addresses: the capacity bound in k rather than n. The figure shades k > 3.

## Caveats

- Logical-layer results, same caveats as E1 to E6 (uniform async jitter, fixed epoch grid, no network delay). The concrete testbed's E19 is the network-layer check of the n = 9 and 25 rows.
- At port scale v2.0 was run for 1,000 intervals and v1.1 not at all; uncoordinated collisions at n = 28,232 are rare even over 5,000 intervals, so that point's interval is wide.
- Equivalence uses intervals recovered from per-config summaries, not per-run values; the 50-run recheck uses fresh seeds.
