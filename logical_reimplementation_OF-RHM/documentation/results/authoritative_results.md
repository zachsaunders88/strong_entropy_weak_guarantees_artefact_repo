# Authoritative Experimental Results

**Project:** Logical OF-RHM — Entropy Governance in Distributed MTD
**Last updated:** 2026-03-25
**Supersedes:** `original_experiment_results.md`, `S2_strengthened_trial_results.md`,
`dead_evaluation.md`, `evaluation_battery_expanded_testing.md`

All results reported here are from live test runs on this machine unless otherwise
indicated. Scripts are run from the repo root with `PYTHONPATH="."`.

> **⚠ Superseded (2026-06-18).** The S2 collision figures in this file are from the
> earlier 500-step runs (single-run 77.0%/76.0%/71.0%; 3-run mean 74.9%/76.1%/74.1%).
> They have been superseded by the SUP-2A extended runs (10 × 1 000 steps per
> condition), the SUP-2B scaling analysis, and the SUP-1B NIST full-suite results.
> The current canonical record is
> record kept with the conference paper sources (not in this repository).
> The conference paper (v16) and thesis (thesis_v3) cite the canonical SUP-2A figures
> (S2: PRNG 74.8%, CSPRNG 74.1%, DEAD v1.0 74.8%, DEAD v1.1 0.0%, upper bound < 0.030%).
> The run records below are retained for provenance.

---

## Master Verdict Table

| Mode | Failure confirmed | Entropy source matters? | DEAD mitigation verdict |
|------|:-----------------:|:-----------------------:|-------------------------|
| S1 — Boot starvation | Yes (100% prediction) | Yes — CSPRNG breaks S1 | Redundant (CSPRNG already sufficient) |
| S2 — Cross-replica correlation | Yes (≈74% collision) | **No** — PRNG ≈ CSPRNG ≈ DEAD (uncoordinated) | **Yes** — epoch-key coordination → 0% collision |
| S3 — Schedule leakage | Yes (σ < 2 ms) | **No** — jitter identical across sources | **Yes** — DEAD jitter raises σ to ~289 ms |
| S4a/b — Snapshot state reuse | Yes (PRNG: 100% replay) | Partial — CSPRNG diverges vIP but not timing | N/A for vIP; S4c fix handles timing |
| S4c — Clone schedule replay | Yes (clones fire simultaneously) | No — shared deadline is structural | **Yes** — resume jitter produces 94 ms divergence |
| S5 — Silent entropy degradation | Yes (undetectable downgrade) | No — downgrade is invisible at output | **Yes** — fail-closed raises RuntimeError |

---

## Experimental Configuration

| Parameter | Value |
|-----------|-------|
| Pool CIDR (S2/S4 constrained) | `10.0.1.0/28` — 14 usable, 5 reserved → **9 effective candidates** |
| Pool CIDR (S1/S4 basic, /24) | `10.0.1.0/24` — 253 usable hosts |
| Replicas (S2) | 5 |
| Mutation interval (S3, S4c) | 1–2 s (as noted per experiment) |
| S2/S3 step count | 500 (primary), 200 (secondary/attacker-metrics) |
| DEAD coordination scope | `"test-scope-s2"` |
| Entropy battery sample size | 65 536 bytes × 20 trials per variant |

---

## S1 — Boot-time Entropy Starvation

**Script:** `tests/reproduce_s1.py`
**Attacker model:** Attacker knows approximate boot time (±60 s); brute-forces 121 seed candidates.

### Vulnerability reproduction

Seed fixed at `123456789` (simulates time-based `int(time.time())` seeding).

| Host | Victim vIP | Attacker prediction | Match? |
|------|-----------|---------------------|--------|
| host-1 | 10.0.1.165 | 10.0.1.165 | ✓ |
| host-2 | 10.0.1.114 | 10.0.1.114 | ✓ |
| host-3 | 10.0.1.140 | 10.0.1.140 | ✓ |
| host-4 | 10.0.1.185 | 10.0.1.185 | ✓ |
| host-5 | 10.0.1.236 | 10.0.1.236 | ✓ |

**Prediction accuracy: 5/5 (100%).**
With a fixed seed, vIP assignment is fully deterministic: the attacker's shadow simulation replays the exact sequence.

### Seed-space characterisation (`tests/attacker_metrics.py`)

| Metric | Value |
|--------|-------|
| Seed-space size (±60 s uncertainty window) | 121 candidates |
| Seeds in window that perfectly predict all assignments | 1 |
| Expected probes until correct seed found (exhaustive search) | 61 |
| Random-guess rate without seed knowledge (1/pool_size) | 0.4% per probe |
| Prediction rate once correct seed is identified | 100% |

### Mitigation (CSPRNG)

Switching both parties to `SecretsProvider` (OS CSPRNG): **0/5 matches**.
CSPRNG draws from `/dev/urandom`; state cannot be seeded or cloned externally.
**S1 is fully closed by upgrading to a CSPRNG.**

---

## S2 — Cross-Replica Correlation (Birthday Paradox)

**Scripts:** `tests/reproduce_s2_advanced.py` (conditions 1–3),
`tests/verify_dead_s2_coordination.py` (condition 4)
**Configuration:** `/28` pool, 5 reserved → 9 candidates; 5 replicas; 500 steps.
**Birthday bound** (k=5, n=9): `1 − (9×8×7×6×5) / 9⁵` = **74.4%**

### Primary results table — 500 steps (run 2026-03-25)

| Condition | Collisions | Rate | 95% Wilson CI | vs. Birthday bound |
|-----------|:----------:|:----:|:-------------:|-------------------|
| PRNG (StandardRandomProvider) | 385/500 | **77.0%** | [73.1%, 80.5%] | +2.6 pp |
| CSPRNG (SecretsProvider) | 380/500 | **76.0%** | [72.1%, 79.5%] | +1.6 pp |
| DEAD v1.0 (entropy only, no coordination) | 355/500 | **71.0%** | [66.9%, 74.8%] | −3.4 pp |
| DEAD v1.1 (epoch-key coordination) | 0/500 | **0.0%** | < 0.60% upper (rule of three) | −74.4 pp |

### All 500-step runs — cross-run consistency

| Run | Date | PRNG rate | CSPRNG rate | DEAD v1.0 rate | DEAD v1.1 rate |
|-----|------|:---------:|:-----------:|:--------------:|:--------------:|
| 1 | 2026-03-18 | 74.0% [70.0%, 77.7%] | 74.6% [70.6%, 78.2%] | 75.4% [71.4%, 79.0%] | 0.0% (<0.60%) |
| 2 | 2026-03-25 | 77.0% [73.1%, 80.5%] | 76.0% [72.1%, 79.5%] | 71.0% [66.9%, 74.8%] | 0.0% (<0.60%) |
| 3 | 2026-03-25 | 73.8% [69.8%, 77.5%] | 77.8% [74.0%, 81.2%] | 75.8% [71.9%, 79.3%] | 0.0% (<0.60%) |
| **Mean** | | **74.9%** | **76.1%** | **74.1%** | **0.0%** |
| **Birthday bound** | | **74.4%** | **74.4%** | **74.4%** | — |

Three independent 500-step runs confirm that conditions 1–3 are statistically
indistinguishable. All CIs overlap and all means sit within 2 pp of the 74.4%
Birthday bound. The underlying rate is invariant to entropy source quality.

### Interpretation

- **Entropy quality is causally irrelevant to S2.** The failure is structural: k
  independent draws from a pool of n candidates collide at the Birthday rate regardless
  of whether those draws come from `random`, `secrets`, or the DEAD cryptographic daemon.
- **DEAD v1.0** (same daemon, no coordination) is the critical isolation condition: it
  rules out entropy quality as the causal variable. The rate remains at 71–75%.
- **DEAD v1.1** introduces epoch-key slot assignment: all replicas fetch a shared epoch
  key, perform an identical deterministic shuffle of the candidate pool, then each
  selects the slot indexed by its unique integer `replica_id`. This partitions the pool
  and guarantees non-collision within an epoch. 0/500 collisions across two independent
  500-step runs; rule-of-three 95% upper bound: 0.60%.

### Attacker metrics derived from S2

| Metric | PRNG | CSPRNG | DEAD+coord |
|--------|:----:|:------:|:----------:|
| Attack success rate | ≈77% | ≈76% | 0.0% |
| Effective vIP address space | 2.1 vIPs | 2.2 vIPs | 9 vIPs |
| Address space reduction | 77% | 76% | 0% |

---

## S3 — Schedule Leakage (Timing Predictability)

**Script:** `tests/reproduce_s3.py` (original); `tests/attacker_metrics.py` (fresh)

### Baseline measurement (original, documented in `original_experiment_results.md`)

Instrumented `MutationScheduler` at 2 s interval; 10 mutation events captured.

| Metric | Value |
|--------|-------|
| Target interval | 2.0 s |
| Observed mean interval | ~1.004 s (dominated by 1 s sleep loop) |
| **Timing sigma (σ)** | **1.3 ms** |
| Avg prediction error (T_prev + interval) | < 1.1 s |
| Entropy source tested | `std_random` and `secrets` (identical result) |

### Entropy-source independence

Re-running with `SecretsProvider` produced jitter of ~1.8 ms — statistically
indistinguishable from the `std_random` result. **Timing predictability is independent
of entropy quality; it is a property of the fixed scheduling interval, not the value
selection.**

### Hit probability derivation (`tests/attacker_metrics.py`, run 2026-03-25)

Measured σ at 1 s interval (Windows): 0.22–3.6 ms across runs (Windows timer resolution
is coarser than Linux; the 1.3 ms Linux figure is the reference value for the paper).
P(hit) computed as `erf(W / (√2 × σ))` using the empirical σ.

| Probe window W | P(hit) — baseline (σ ≈ 1.3 ms) | P(hit) — DEAD jitter (σ ≈ 289 ms) |
|:--------------:|:-------------------------------:|:----------------------------------:|
| ±1 ms | ~54% | ~0.3% |
| ±10 ms | ~100% | ~2.8% |
| ±100 ms | ~100% | ~27% |

DEAD's jitter is drawn from `get_jitter(interval, jitter_fraction=0.5)` which gives a
uniform distribution on `[interval, 1.5 × interval]`; the theoretical σ for a
uniform[0, 0.5×interval] jitter term is `0.5 × interval / √12 ≈ 289 ms` at interval=2 s.

---

## S4 — Snapshot/Clone State Reuse

### S4a/S4b — vIP replay (script: `tests/reproduce_s4.py`, run 2026-03-25)

| Provider | Clone A vIP | Clone B vIP | Outcome |
|----------|------------|------------|---------|
| PRNG (`WeakBootProvider`, seed=12345) | 10.0.1.189 | 10.0.1.189 | **MATCH — replay confirmed** |
| CSPRNG (`SecretsProvider`) | 10.0.1.119 | 10.0.1.238 | Divergence — S4 mitigated for vIP |

**PRNG:** `pickle` serialises the `random.Random` internal state. Both clones resume
the identical deterministic sequence. 100% match rate (confirmed deterministic; rate
measurement not required).

**CSPRNG:** `secrets` draws from the OS at the point of the call; the OS entropy pool is
not part of the Python object state and is not pickled. Clones draw independently.

### S4 clone match rate over 200 trials (`tests/attacker_metrics.py`)

| Provider | Match rate | Theoretical | Interpretation |
|----------|:----------:|:-----------:|----------------|
| PRNG | **100.0%** (200/200) | 100% | Fully deterministic; every clone pair replays identically |
| CSPRNG | **13.5–16.5%** | 11.1% (1/9) | Random Birthday chance; not exploitable |

The CSPRNG match rate being near 1/9 (Birthday chance) confirms clones are statistically
independent — the elevated rate above 11.1% is sampling noise over 200 trials.

### S4c — Clone schedule timing divergence (script: `tests/verify_dead_s4c.py`, run 2026-03-25)

Without the S4c fix, two clones restored from the same snapshot share the `history[-1]`
timestamp and fire their first post-resume mutation at the same moment.

The `MutationScheduler.start()` fix draws a per-host random offset at resume time, seeded
from the active entropy provider.

| Metric | Value |
|--------|-------|
| Snapshot base timestamp | 1774388165.79 |
| Clone A first mutation | 1774388166.96 |
| Clone B first mutation | 1774388166.86 |
| **Timing delta** | **94.2 ms** |
| Divergence threshold | 10 ms |
| **Result** | **PASS — mitigation confirmed** |

Clone deadlines diverge by 94.2 ms immediately after resume. An attacker cannot predict
which clone will mutate first, nor synchronise probes to the shared deadline.

---

## S5 — Silent Entropy Degradation

**Script:** `tests/reproduce_s5.py` (run 2026-03-25)

### Failure reproduction

`FaultyProvider` raises `RuntimeError` on every `choice()` call. `ResilientVIPPool`
silently catches the exception and falls back to `random.choice()`.

| Configuration | Primary entropy | Fallback entropy | Outcome | Security impact |
|--------------|:--------------:|:----------------:|---------|-----------------|
| PRNG | `random` (fails) | `random` | Assigned vIP | Neutral — stays weak |
| CSPRNG | `secrets` (fails) | `random` | Assigned vIP | **Silent downgrade** |

In the CSPRNG case, the system continues operating and assigns valid vIPs, but entropy
quality has silently degraded from cryptographic to predictable. No log event, metric, or
output distribution change distinguishes the degraded state from the healthy state.

### Analytical attacker metrics

| Metric | Value |
|--------|-------|
| Operator detection probability | **0%** — no observable signal |
| Attacker observability advantage | 100% — entropy source is fully compromised, indistinguishable from healthy system |
| Secondary vulnerability enabled | S1 (seed brute-force) and S2 (Birthday collision) become applicable to the now-weak fallback |

### DEAD mitigation

`DeadEntropyProvider.choice()` raises `RuntimeError` on any HTTP failure (fail-closed):

```python
raise RuntimeError(f"DEAD Service Unavailable: {e}") from e
```

An operator is immediately notified via the uncaught exception propagating to the
controller's request handler. **Detection probability: 100%. Availability trade-off:
explicit (service returns 5xx) rather than implicit (silent quality degradation).**

---

## DEAD Entropy Quality Battery

**Scripts:** `controller/dead/eval_battery.py`
**Data:** `batter_eval_out/summary.csv` (20 trials × 2 variants, 65 536 bytes per trial)
**Statistical tests:** χ² uniformity, Shannon entropy, min-entropy, runs test (z-score),
lag-1 autocorrelation.

### Aggregate statistics (computed from raw CSV, 2026-03-25)

| Metric | SystemRandom | EMN (DEAD) | Interpretation |
|--------|:------------:|:----------:|----------------|
| Generation time (mean) | **1.67 ms** | **1 811 ms** | EMN is ~1 083× slower |
| Generation time (stdev) | 0.25 ms | 136 ms | |
| χ² p-value range | [0.098, 0.987] | [0.148, 0.998] | |
| χ² pass rate (p > 0.05) | **20/20** | **20/20** | Both pass all trials |
| Shannon entropy H̄ | 7.9999624 bits | 7.9999645 bits | Max = 8.0 bits |
| Min-entropy H̄_min | 7.9709 bits | 7.9724 bits | Both within 0.03 bits of max |
| Mean \|lag-1 correlation\| | 4.5 × 10⁻⁴ | 3.8 × 10⁻⁴ | Near-zero; no serial correlation |
| Max \|lag-1 correlation\| | 1.07 × 10⁻³ | 1.20 × 10⁻³ | |

### Interpretation

Output quality is statistically **indistinguishable** between `SystemRandom` and EMN.
Both pass the full test battery across all 20 trials. Shannon H and min-entropy differ
by less than 0.002 bits. The ~1 083× throughput overhead of EMN reflects its
cryptographic mixing operations (256-bit internal state, per-block HMAC updates, periodic
reseeding) rather than any quality improvement — the security value of EMN is in
governance properties (freshness bounds, coordination primitives, fail-closed behaviour),
not raw statistical output quality.

---

## Attacker Metrics Summary

Derived from `tests/attacker_metrics.py` (run 2026-03-25, 200 S2 steps, 200 S4 trials,
8 S3 events). See `implementation_plans/attacker_metrics_plan.md` for derivation methods.

| Mode | Metric | Baseline (std_random / CSPRNG) | Mitigated (DEAD) |
|------|--------|:------------------------------:|:----------------:|
| S1 | Prediction rate (correct seed known) | **100%** | ~0.4% |
| S1 | Brute-force seed space (±60 s window) | **121 candidates** | 2^256+ |
| S1 | Expected probes to successful compromise | **61** | Infeasible |
| S2 | Attack success rate (CSPRNG) | **≈76%** | **0.0%** |
| S2 | Effective address space (CSPRNG, 9 candidates) | **≈2.2 vIPs** | **9 vIPs** |
| S2 | Address space reduction | **≈76%** | **0%** |
| S3 | P(hit) within ±1 ms probe window | **~54%** | ~0.3% |
| S3 | P(hit) within ±10 ms probe window | **~100%** | ~2.8% |
| S3 | P(hit) within ±100 ms probe window | **~100%** | ~27% |
| S4 | Clone match rate (PRNG) | **100%** | N/A |
| S4 | Clone match rate (CSPRNG — Birthday chance) | ~13% | ~11% (unchanged) |
| S4c | Clone schedule timing divergence | **< 1 ms (synchronised)** | **94.2 ms** |
| S5 | Silent downgrade operator detection probability | **0%** | **100%** (fail-closed) |

---

## Notes on Measurement Environment

- All fresh runs: Windows 11, Python 3.13.3.
- **S3 sigma** measured at 0.22–3.6 ms on Windows (timer resolution ~1–15 ms);
  the reference figure of **1.3 ms** comes from a Linux run recorded in
  `original_experiment_results.md`. The security conclusion is unchanged: any σ < 10 ms
  gives P(hit|±10ms) ≈ 100%.
- S2 run-to-run variation (±5 pp) is expected sampling noise; all CIs overlap and all
  bound the true rate near the 74.4% Birthday bound. Two independent 500-step runs
  confirm this.
- The DEAD server (uvicorn, port 8000–8010) must be running for DEAD conditions.
  Scripts start it as a subprocess automatically; allow 5 s startup time.
