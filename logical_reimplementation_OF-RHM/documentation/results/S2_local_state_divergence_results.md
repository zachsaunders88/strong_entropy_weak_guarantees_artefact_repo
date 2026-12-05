# S2 Local-State Divergence and Coordination Strategies

**Date:** 2026-10-08
**Scripts:** `tests/s2_local_state_divergence.py` (experiment), `tests/s2_coordination_strategies.py` (strategies), `tests/test_s2_coordination_strategies.py` (property tests)
**Raw results:** `documentation/results/s2_local_state_divergence.json`
**Protocol:** 10 runs × 1,000 lockstep steps (or 1,000 mutation intervals, async) per configuration, seed `2026`. CIs are 95% t-intervals across runs, because steps within a run are serially dependent once local state persists.
**Status:** Investigation only. No change to `controller/`, the paper, or any published figure.

---

## Question

DEAD v1.1 closes S2 by having every replica shuffle its candidate list with a shared epoch key and take the slot at its `replica_id`. `VIPPool.choose_new_vip` builds that list *after* filtering through two replica-local structures, `in_use_map` and `history_by_host`. The no-collision guarantee therefore needs every replica to hold an identical candidate list, which means identical local state. Two questions follow:

1. Does the published mechanism keep its guarantee once local state is allowed to persist and diverge, as it does in the running controller?
2. Is there a coordination scheme that keeps the epoch key and lets local pool state vary independently per replica?

## Why the published results did not see this

Every coordinated S2 harness (`s2_collision_scaling.py`, `s2_extended_runs.py`, `s2_port_axis_replication.py`, `s2_epoch_rotation.py`) does two things before each draw: it deletes the host's `in_use_map` entry and sets `current_vip = None`. As a result `_release_vip` never runs and `history_by_host` stays empty. Every replica therefore shuffles the same list, which is exactly the precondition. The harnesses also mutate all replicas in lockstep. The deployed `MutationScheduler` fires each host on its own deadline, polls every 1.0–1.5 s, and gives clones independent start offsets (S4c), so replicas are never in lockstep. The Mininet S2 experiment (`concrete_reimplementation_OF-RHM/experiments/s2_network_collision.py`) uses the same reset and has no coordinated condition, so nothing at the network layer has tested this either.

The running controller's defaults are in the failure regime: `configs/dev.yaml` sets `mutation_interval: 30` and `app.py` hard-codes `reuse_timeout_s=60`, which gives a two-interval reuse window (T = 2).

## Experiment design

| Group | Timing | Purpose |
|---|---|---|
| E1 | Lockstep | Published mechanism (unmodified `VIPPool.choose_new_vip`) with persistent local state. Sweeps reuse window T, replicas k, pool n, hosts per replica m, key cadence. Includes the reset-harness control. |
| E2 | Lockstep | Strategy comparison. |
| E3 | Asynchronous | Strategy comparison. Each host mutates at t + I + U[0, 0.5 I] from a random phase. Collision is measured on concurrent holdings, as the fraction of time any address is held by two hosts. |
| E4 | Asynchronous | Robustness of the proposed strategy to an undersized quarantine and per-replica clock skew. |

**Time unit:** one mutation interval, I. **Reuse window T:** T = 1 excludes the current address; T = 2 also excludes the previous one. **Key cadence:** *static* means one key per run, as in every published harness. *1* means a new key every interval, the journal §6 proposal. *15* is the deployed 30 s epoch at I = 2 s.

**Pools:** n = 9 is the headline /28 regime, n = 25 a /27, and n = 249 a /24, each with five addresses reserved.

**Metrics:**
- **failure:** draws with no eligible address. The mutation aborts fail-loud and the host keeps its address.
- **reuse:** draws that broke the reuse policy.
- **churn:** the fraction of draws that changed address.
- **attacker:** the hit rate of an observer who records the host's last 100 addresses, drops the T most recent, and guesses uniformly among the rest. It equals 1/(n − T) for uniform selection over the pool and 100% for an address that cycles deterministically. It assumes the strategy obeys the reuse policy, so it understates exposure for strategies with high reuse violations (see `shared_slot` below).

**Controls reproduced:**
- Reset harness, static key: 0.00% collisions.
- Reset harness, per-step key: 0.00% collisions with 88.9% churn, matching `s2_epoch_rotation.py`.
- Uncoordinated draws: the Birthday rate (74.8% at n = 9, k = 5), with attacker hit 1/(n − T) at every T.

---

## Finding 1: the published mechanism loses its guarantee once local state persists

E1, lockstep, n = 9, k = 5, m = 1. Collision rate (95% CI across runs):

| T | DEAD v1.1, static key | DEAD v1.1, key per interval | Uncoordinated |
|---|---|---|---|
| 0 | 0.00% | 0.00% | 74.82% |
| 1 | 50.00% [20.8, 79.2] | 39.57% [38.9, 40.3] | 75.12% |
| 2 | 73.31% [54.5, 92.1] | 47.91% [46.9, 48.9] | 74.30% |
| 4 | 75.89% [62.7, 89.1] | 53.49% [52.6, 54.4] | 74.79% |
| 6 | 65.57% [54.6, 76.6] | **99.13%** [98.9, 99.4] | 73.83% |

- At T = 2, the controller's actual configuration, coordination performs no better than no coordination at all. At high T with per-interval keys it performs *worse* (99.1% against 74%). Replicas whose lists differ by a few excluded addresses, shuffled with the same seed, select in lockstep onto each other's addresses.
- **Static key with T ≥ 1 also makes addresses predictable.** The host cycles deterministically through T + 1 addresses, so the attacker hit rate is about 100% even in runs without collisions. The wide static-key CIs reflect this: each run settles into a deterministic cycle that either always or never collides.
- **`in_use_map` divergence alone is enough.** With two hosts per replica and no reuse window (m = 2, T = 0, static key), collisions reach 80% at k = 3 and 70% at k = 4. With m = 2 and T = 2 on a /24, they reach 26.4% [2.7, 50.1].
- **On a /24 with a per-interval key and T ≥ 1,** collisions are 1.3–3.2% against an uncoordinated 3.5–4.1%. Coordination recovers part of the Birthday effect, never all of it.

## Finding 2: under asynchronous timing, redrawing the assignment at every key change collides even with no local state

E3, T = 0 and m = 1, which isolates timing from local state. Fraction of time with a collision:

| n | DEAD v1.1, static key | Key per interval | 15-interval epoch (deployed 30 s) | Uncoordinated |
|---|---|---|---|---|
| 9 | 0.00% (churn 0%) | **42.93%** | 2.94% (churn 7.3%) | 74.51% |
| 25 | 0.00% (churn 0%) | 16.59% | 1.11% (churn 7.9%) | 34.45% |
| 249 | 0.00% (churn 0%) | 1.69% | 0.09% (churn 8.2%) | 3.87% |

At a key change, a replica that has already mutated holds its new slot while one that has not yet mutated still holds its old slot. The two slots come from different permutations, so they coincide with probability about 1/n per pair. This affects every scheme that recomputes the assignment from scratch at each key: `dead_v1_1`, `shared_slot` and `rotating_lane` all sit at 43% for n = 9 with a per-interval key. Two consequences:

- **The journal §6 recommendation (rotate the key every interval, "0/10,000, 88.9% churn") holds only in lockstep.** Under realistic scheduling it roughly halves the Birthday rate rather than eliminating it.
- **The deployed 30 s epoch also collides at its boundaries** (2.9% at n = 9) while confining churn to about 7–8%. The published 0/10,000 came from a single key per run, which has no boundaries.

There is also an interaction with S3. The jitter that mitigates S3 is precisely what desynchronises replicas, so the S3 and S2 mitigations cannot each be evaluated in isolation.

## Finding 3: a guarantee that survives local divergence requires a partition

**Proposition.** Let each replica choose `f_r(σ, λ_r)`. Here σ is the shared state (pool, fleet size, epoch keys) and λ_r is local state that can exclude arbitrary addresses. Let R_r(σ) be the set of addresses replica r can reach under some local state. If collisions must be zero for every combination of local states, the sets R_r must be pairwise disjoint.

*Proof.* If a ∈ R_r ∩ R_s, choose λ_r and λ_s that lead r and s to a. ∎

**Corollary (capacity).** Since ΣR_r ≤ n, some replica can reach at most ⌊n/k⌋ addresses. A host that must avoid its own last T addresses and its m − 1 siblings' current addresses needs |R_r| ≥ m + T to avoid failing. At n = 9, k = 5, ⌊n/k⌋ = 1, so **no communication-free scheme can provide zero collisions together with any reuse window in the headline regime.** The /27 (5 ≥ 1 + 2) and /24 regimes clear the bound.

**Asynchronous extension.** If address a leaves R_r at time τ, it must not enter another replica's reachable set before τ + G, where G is the longest gap between two mutations of a host (plus clock skew). Before then, r's host may still be holding it. A scheme that redraws the partition at every epoch moves almost every address at every boundary, which is Finding 2. A partition that is fixed forever satisfies the condition but leaks it: an observer learns a host's lane and its exposure grows by a factor of k.

## Proposed fix: drifting lanes with quarantine

The design rule is that every input to the cross-replica decision is common knowledge, and local state is consulted only within the replica's own region.

1. **Partition.** At epoch 0 the shared pool is split into k balanced lanes from the epoch key: the same keyed permutation as the published code, dealt round-robin, with a key-derived offset so the short lane rotates.
2. **Drift.** At each later epoch, S transpositions derived from that epoch's key each swap one address between two lanes. Every replica computes the identical partition from the key sequence, which a property test checks with trackers that advance at different rates.
3. **Quarantine.** An address that enters lane r at epoch e cannot be selected by r until `epoch_start(e) + Q`, with Q ≥ G + 2 × skew. By then its previous owner has mutated off it.
4. **Local filtering inside the lane.** The draw uses the replica's own CSPRNG over lane − quarantined − `in_use_map` − `history_by_host`. Under pressure, the reuse window is relaxed before any hard constraint is: a reuse violation is preferred to a collision.

This keeps both things you asked for: the epoch key remains the only coordination channel, and `in_use_map`/`history_by_host` stay fully local and free to diverge.

### Results

E3, asynchronous, key per interval, T = 2, m = 1:

| Strategy | n = 9 collision | n = 25 collision | n = 249 collision | n = 249 churn | n = 249 attacker hit |
|---|---|---|---|---|---|
| Uncoordinated | 74.33% | 34.74% | 3.74% | 100% | 0.40% |
| DEAD v1.1 (published) | 61.98% | 26.26% | 2.64% | 100% | 0.41% |
| Shared slot (discard local maps) | 42.72% | 16.56% | 1.79% | 99.6% | 0.40% |
| Rotating lane | 45.71% | 16.81% | 1.84% | 100% | 0.40% |
| **Drifting lane, S = 1** | 17.75%\* | **0.00%** | **0.00%** | 100% | 1.24% |
| **Drifting lane, S = 32** | — | — | **0.00%** | 100% | **0.43%** |

\*All n = 9 drifting-lane collisions follow from failures (13.75% of draws): the capacity bound above, not a safety violation.

- **Zero collisions, zero failures and zero reuse violations** in every n = 25 and n = 249 configuration tested. That covers T ∈ {0, 2, 10}, m ∈ {1, 2}, static, 15-interval and per-interval keys, and S ∈ {1, 4, 16, 32, 64}. With two hosts per replica on a /24, the alternatives sit at 6.5–15.3%.
- **Drift rate closes the partition's exposure cost.** The attacker hit rate falls from 2.0–2.1% (static partition, about 1/(n/k − T)) to 1.24% at S = 1, 0.67% at S = 4, 0.46% at S = 16, 0.43% at S = 32, and 0.41% at S = 64. The uncoordinated baseline is 0.40–0.41%. At S = 32 per interval on a /24, the exposure cost is within 0.03 percentage points of fully random selection.
- **`shared_slot` is the "discard the maps" option.** It is collision-free only in lockstep. Its reuse violations reach 92% at the deployed epoch length, because the host sits on one address for the whole epoch. The attacker column understates this: a naive "same address again" guess succeeds 92% of the time.

### Robustness (E4, n = 249, T = 2, S = 32)

| Quarantine (× maximum gap) | Collision | Entry collision |
|---|---|---|
| 0 | 0.445% [0.33, 0.56] | 0.245% |
| 0.5 | 0.031% | 0.042% |
| 0.75 | 0.004% | 0.015% |
| 1.0 | **0.000%** | **0.000%** |

Removing the quarantine brings collisions back, so it carries real weight in the safety argument. Per-replica clock skew of ±0.05, ±0.10 and ±0.25 intervals, with and without the 2 × skew margin, produced no collisions in 10,000 intervals each. The skew failure needs a coincidence within one lane in a narrow window, so it is rare. The formal requirement Q ≥ G + 2 × skew still stands.

### Pool-size sweep (E5)

**Figure:** `documentation/results/figures/fig_s2_pool_size_sweep.pdf` (generator `tests/plot_s2_pool_size_sweep.py`). The figure plots the uncoordinated and v1.1 series from E5 and the DEAD v2.0 controller implementation from E6, not the prototype in the table below.

The sweep runs at the controller defaults (k = 5, m = 1, T = 2, one key per interval, asynchronous) over 19 pool sizes from 9 to 249. Pools not in E1–E4 come from `10.0.4.0/24` with the same five reservations. E5 configurations seed independently of E3, so the n = 9, 25 and 249 points differ from the E3 table within run-to-run noise.

| n | Uncoordinated | DEAD v1.1 | Drifting lanes | Drifting: reuse violations | Drifting: failures |
|---|---|---|---|---|---|
| 9 | 74.3% | 61.9% | 17.2% | 48.9% | 13.5% |
| 14 | 55.2% | 43.5% | 0.34% | 24.0% | 0.83% |
| **15** | 52.5% | 40.7% | **0.00%** | 16.7% | 0.00% |
| 20 | 41.8% | 31.5% | 0.00% | 1.11% | 0.00% |
| 25 | 34.4% | 25.5% | 0.00% | 0.00% | 0.00% |
| 249 | 3.80% | 2.62% | 0.00% | 0.00% | 0.00% |

- Uncoordinated replicas follow the independent-draw birthday bound across the whole range. The 74% result is a property of the attack and does not depend on any mitigation.
- DEAD v1.1 with persistent local state stays at 66–83% of the uncoordinated rate at every pool size (83% at n = 9, about 70% on the /24). It never separates from the birthday curve.
- Drifting lanes reach zero collisions at exactly n = 15 = k(m + T), the capacity bound. Below it, collisions come only from failed mutations.
- Between n = 15 and 20, drifting lanes are collision-free but still break the reuse window on some draws. Quarantined addresses reduce how many addresses a lane can use, so the practical threshold for full reuse compliance sits slightly above the bound (n ≈ 25 here).

### DEAD v2.0 controller implementation (E6)

The prototype was promoted into `controller/` (`controller/lanes.py`, `VIPPool.configure_lanes`), with DEAD serving clock-aligned epoch keys by index (`controller/dead/epoch.py`, `/epoch_key?epoch=e`, `/epoch_keys`). E6 runs that code unmodified through the same asynchronous harness (strategy `dead_v2`).

**Why the construction changed.** The prototype accumulates swaps from a keyed deal without limit, so a replica needs every key since the start. Bounding that with a periodic fresh deal moves about (1 − 1/k) of every lane at once. With the quarantine, that empties small lanes for a quarantine period, and mutations fail. The controller uses a sliding window instead:
- Positions in the sorted pool belong to lane p mod k.
- The arrangement at epoch e applies the transpositions defined by the last W keys (W = 120 by default).
- Each epoch adds one set of transpositions and drops one, so the partition drifts by a bounded amount, never jumps, and stays exactly balanced.
- A cold replica needs only W keys and replays no history.
- The mean number of transpositions per epoch S may be fractional. Its default is the mixing floor n ln n / W (11.5 for n = 249, 0.34 for n = 15). `configure_lanes` rejects any setting below the floor, because an unmixed window leaves lanes close to the public sorted deal.

**Results (10 runs × 1,000 intervals, k = 5, asynchronous, one key per interval, default S):**

| n | m | T | Collision | Failures | Reuse violations | Attacker hit (uniform) |
|---|---|---|---|---|---|---|
| 9 | 1 | 2 | 2.12% | 2.50% | 66.8% | 4.29% (14.3%) |
| 14 | 1 | 2 | 0.06% | 0.22% | 20.5% | 7.26% (8.33%) |
| 15 | 1 | 2 | 0.01% | 0.06% | 10.3% | 7.69% (7.69%) |
| 18 | 1 | 2 | 0.004% | 0.03% | 5.09% | 6.57% (6.25%) |
| 20 | 1 | 2 | **0.00%** | 0.00% | 1.23% | 6.06% (5.56%) |
| 25 | 1 | 2 | 0.00% | 0.00% | 0.14% | 4.72% (4.35%) |
| 25 | 1 | 10 | 0.00% | 0.00% | 45.8% | 2.35% (6.67%) |
| 249 | 1 | 0, 2, 10 | 0.00% | 0.00% | 0.00% | 0.42–0.47% (0.40%) |
| 249 | 2 | 0, 2, 10 | 0.00% | 0.00% | 0.00% | 0.42–0.47% (0.40%) |

(Rerun 2026-10-15 on the final code, keyed lane stream; see "Rerun after the improvement plan" below. The prose numbers in this section are from the rerun.)

Uniform hit rate is 1/(n − T). Where v2.0 often relaxes the reuse window (n = 9, and n = 25 with T = 10), the attacker's rule of excluding the T most recent addresses is wrong, so its hit rate falls below uniform. Those rows say nothing about exposure.

- **Attacker exposure.** On the /24 the default drift gives 0.45% against 0.40% uniform, and S = 24 or 48 gives 0.42% and 0.41%. The prototype needed S = 32 to reach 0.43%. The window construction therefore removes most of the predictability cost of a partition at the default setting.
- **Small pools.** Below the capacity bound v2.0 is far better than the prototype: at n = 9, 2.12% collisions against 17.2%, because fractional drift keeps quarantine load low. Between n = 15 and 18 a residual of at most 0.01% remains, from rare failed mutations (0.03–0.06%) that leave a host on an address its lane has given up. The prototype was exactly zero at n = 15 and 16 because it drifted less there. From n = 20 v2.0 is exactly zero in every configuration.
- **Robustness (n = 249, T = 2).**

  | Quarantine factor | Collision |
  |---|---|
  | 0 | 0.26% |
  | 0.5 | 0.04% |
  | 0.75 | 0.002% (entry 0.003%) |

  Clock skew of ±0.1 and ±0.25 intervals, with or without margin, gave 0%. The quarantine still carries the safety argument.
- **No regression.** The history pruning added to `VIPPool._release_vip` leaves v1.1 unchanged: re-running E1 reproduces all 106 configurations exactly.

### Fail-loud behaviour and lane leasing (E7)

**Scripts:** `tests/s2_membership_experiment.py`, using the simulator `tests/s2_fleet_sim.py`. The simulator runs the controller's own `MutationScheduler.poll_once`, lane allocator and `LaneLease` client on a simulated clock. **Raw results:** `documentation/results/s2_membership.json`. 10 runs per scenario, 400 intervals each. One interval stands for the controller's 30 s. Since the 2026-10-15 rerun the simulator runs the scheduler as deployed: each host fires at last + I + U[0, I/4] and a replica wakes at its next due host or 1 s (scaled) later; the quarantine covers I + R.

**What was built.**
- **Fail over on entropy, fail closed on coordination** (`controller/health.py`).
  - DEAD-sourced jitter falls over to the OS CSPRNG, never `random`, and the fall-over is recorded.
  - The S4c start offset never falls over: startup waits up to `startup_timeout_s` for DEAD, then refuses to start.
  - Under lanes, the scheduler withdraws a host one poll before another replica could take its address (`VIPPool.safe_until`, computed from keys already held, so it works during an outage). It restores the host when allocation succeeds again.
  - `/health` reports healthy, degraded or withdrawn, and returns 503 unless healthy.
- **Lane leasing** (`controller/dead/leases.py`, `controller/membership.py`).
  - A replica leases any free lane of a fixed lane count. It renews with a counter it increments on every attempt, and gives the lane back after withdrawing its hosts.
  - DEAD treats a counter it has already seen as a snapshot clone. It revokes the lease, so both copies withdraw and lease again.
  - A lapsed lane is not handed out as safe until expiry plus `stale_s`.

**Results (mean, with the maximum over 10 runs in parentheses):**

| Scenario | Collision (time fraction) | Other |
|---|---|---|
| Membership (8 leased lanes, n = 64 or 249: join, clean leave, crash, join, clone) | 0 outside the clone window | Clone detected after 1.85 (n = 64) and 1.59 (n = 249) intervals, max 2.05; 0.41 to 0.60 intervals collided inside the window; join into a free lane 0.03 intervals |
| Crashed lane taken over, crashed hosts answer for 1 or 2 intervals | 0 | Joiner waits 1.65 (1.76) intervals |
| … crashed hosts answer for 6 intervals | 0.12% (0.30%) | Staleness assumption broken |
| … crashed hosts answer for 15 intervals | 0.28% (0.64%) | Staleness assumption broken |
| Clone, static lanes (5) | 7.96% after the first 5 intervals, persisting | The S4d analogue under v2.0 |
| Clone, leased lanes (8) | 0 after detection | 4.23% of the first 5 intervals |
| DEAD outage for one replica, 20 intervals, static lanes, n = 30 | 0 with withdrawal; 1.25% (2.41%) without | Withdrawal costs 0.99% of host-time |
| … n = 64 | 0 with withdrawal; 0.60% (1.13%) without | Same cost |
| Same outage, leased lanes | 0 | Lease lapses and is re-acquired after |

- **Withdrawal is necessary.** Without it, a replica cut off from DEAD keeps hosts on addresses that drift into other lanes. With it, the outage costs only those hosts' availability for its duration.
- **Leasing closes the clone case that static lanes cannot.** Clones under static lanes share a lane for good, at 7.96%, comparable to the paper's 11.0% S4d figure. Under leasing the shared lane lasts until the second renewal after the fork, about 40 s, and nothing collides afterwards. The collisions inside that window are unavoidable: at the moment of cloning, both copies hold identical addresses.
- **Leasing's remaining assumption is staleness.** It assumes a crashed replica's hosts stop answering on their addresses within about 70 s of the crash (lease expiry plus `stale_s`). Breaking that by minutes produced a small collision rate when another replica took over the crashed lane, and only when no spare lane was free (`takeover` uses 4 lanes, all held).
- **Idle lanes cost capacity.** The capacity bound becomes n ≥ L(m + T) for lane count L, not fleet size. Clones and joins need spare lanes; with all lanes held, a re-leasing clone gets `full` and its hosts stay withdrawn.
- **The lease table is per-instance state.** Key serving replicates (deterministic keys); leasing needs one authority per scope.

### Rerun after the improvement plan (2026-10-15)

E6 and E7 were rerun on the final code (IMP-13): lane transpositions from a keyed HMAC stream (IMP-3) instead of `random.Random`, and, for E7, the scheduler's per-host firing (IMP-11), the clone resuming its original's scheduler (IMP-9), the instance tag (IMP-8) and the purpose contexts. Commands: `python3 tests/s2_local_state_divergence.py --group E6`, `python3 tests/s2_membership_experiment.py`, `python3 tests/plot_s2_pool_size_sweep.py`.

**E6 against the previous run.** 35 configurations x 4 metrics. 13 new means fall outside the old 95% interval, which is in line with chance for two independent 10-run samples (about 11% expected; 9.3% seen). Only one pair of intervals does not overlap (n = 9, reuse violations 65.8% against 66.8%, below the capacity bound). Zero-collision status is unchanged in every configuration: exactly zero from n = 20, at most 0.012% at n = 15 to 18. The construction's distribution is unchanged; only the source of words differs.

**E7 against the previous run.** The final run uses the scheduler as deployed, including the wake delay drawn from DEAD (added after E8 caught a signal-latency regression in per-host mode). Cells outside their old interval were traced by rerunning with `mutation_jitter=0` (the shared poll) on the final code:
- Clone detection (1.34 to 1.85 intervals at n = 64, 1.59 at n = 249) and the clone-window collision time with it: the twin learns of the fork at its first renewal after cloning and the original at its next one, a renewal period later, so detection falls in [1, 2] intervals plus a poll, at a phase set by each scenario's timeline. Changing wake timing moves that phase; every run stays within two renewals (max 2.05).
- Outage unserved time (1.00% to 0.99%): the shared poll gives back 0.998%, the old value. Per-host wake-ups withdraw a host closer to its deadline.
- Clone, static lanes, after the first 5 intervals (9.1% to 8.0%): the shared poll gives 8.3%, inside the old interval.
- Membership unserved host-time (2.2 to 3.5 x 10^-5): unchanged under the shared poll, so it comes from the simulator's clone and poll-gap changes in IMP-9; it stays negligible.
- Takeover with hosts answering for 6 intervals (0.03% to 0.12%): the staleness assumption is broken in this scenario by design, and the rate stays small.

**Restore grid (IMP-8, IMP-9; `restore` scenarios, n = 64, 10 runs).** Collision-time fraction for the clone pair before and after fork detection, and whether its first post-restore mutations coincide within 1 ms:

| Lanes | DEAD placement | Trigger | Before detection | After | First mutation simultaneous | Detection (intervals) |
|---|---|---|---|---|---|---|
| static | external | none | 9.09% | 8.13% | 10/10 | never |
| static | external | hook or clock jump | 9.72% | 8.35% | 0/10 | never |
| static | sidecar, kernel cloned | none | 100% | 100% | 10/10 | never |
| static | sidecar, kernel cloned | hook or clock jump | 12.02% | 8.54% | 0/10 | never |
| leased | external | none or lease only | 16.19% | 0 | 3/10 | 1.30 |
| leased | external | hook or clock jump | 15.48% | 0 | 0/10 | 1.29 |
| leased | sidecar, kernel cloned | none or lease only | 21.78% | 0 | 3/10 | 1.34 |
| leased | sidecar, kernel cloned | hook or clock jump | 19.87% | 0 | 0/10 | 1.33 |

(Static lanes never detect a fork: "before" is the first 20 intervals after cloning, "after" the rest.) Clock jump and hook coincide by construction in the simulator; the clock heuristic is untested on a real hypervisor. Under per-host firing a clone without a restore trigger fires in step with its original even with an external DEAD, so the triggers, not poll noise, now carry S4c.

**Lane computation cost (IMP-3, EV-15).** `tests/bench_lane_derivation.py`, `lane_derivation_cost.json`: cold `lane_of` 0.17 / 0.20 / 1.30 ms and warm 0.011 / 0.014 / 0.056 ms at n = 9 / 25 / 249 (W = 120, S at the mixing floor), against 0.67 to 0.97 ms cold and warm before the keyed stream and transposition cache.

---

## What the proposed fix costs

- **Shared fleet size.** k must be known to every replica and static. The published mechanism already requires sequential `replica_id`s and a static fleet, so this adds no new limitation, but elastic join/leave stays open.
- **Key history.** Replicas need past epoch keys, or must track every epoch, to replay drift. The deployed `EpochManager` serves only the current key. Options are a `GET /epoch_key?epoch=e` endpoint, or DEAD serving the current partition digest directly.
- **Bounded mutation gap.** The quarantine depends on an upper bound G on the gap between a host's mutations. The scheduler provides about I + 1.5 s, unless a mutation is aborted and retried. A host that cannot mutate (failure) can outstay its quarantine; that is the n = 9 regime.
- **Capacity.** The fix needs ⌊n/k⌋ ≥ m + T, plus room for quarantine. The proposition shows that every communication-free scheme carries this constraint; drifting lanes do not add it.

## Caveats

- These are logical-layer results. The asynchronous model uses uniform jitter, a fixed epoch grid (the deployed `EpochManager` expires keys lazily, but the windows are still shared), and no network delay.
- The attacker model is a simple frequency observer. It does not model an attacker who infers lane membership from cross-host observation.
- Runs use a fixed seed. Local draws use a seeded PRNG in place of a CSPRNG; generator quality has no bearing on S2, which the published result already establishes.
- The `drifting_lane` prototype lives in `tests/`, not `controller/`, pending a decision.

## Incidental findings

- `controller/app.py` builds `VIPPool` without `replica_id` or `coordination_scope`. `configs/dev.yaml` sets `coordination_scope`, but the controller never passes it on, so coordination is never active in the deployed wiring.
- `history_by_host` grows without bound; `max_history_len` is stored but never applied. The experiment prunes entries older than the reuse window, which changes run time only.

## Implications to decide on (not acted on)

1. **The camera-ready's "DEAD v1.1 fully closes S2"** holds under the harness's reset and lockstep conditions, not under persistent local state or asynchronous scheduling. The journal needs to restate the scope of that claim, at minimum.
2. **The journal §6 per-interval rotation paragraph** (0/10,000, 88.9% churn) is lockstep-only, and under asynchronous timing it collides at 42.9% (n = 9). As written it should not stand.
3. **The proposition, the async extension and drifting lanes** together are candidate new material: a negative result about the published mitigation, a necessity argument, and a mechanism that meets it with measured costs.
