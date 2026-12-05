# S2 Strengthened Trial Results (500 Steps)

**Date:** 2026-03-18
**Scripts:** `tests/reproduce_s2_advanced.py`, `tests/verify_dead_s2_coordination.py`
**Pool:** `10.0.1.0/28` (14 usable, 5 reserved → 9 effective candidates)
**Replicas:** 5
**Steps:** 500

---

## Results Table

| Condition | Rate | 95% CI | Notes |
|-----------|------|--------|-------|
| PRNG (StandardRandomProvider) | 74.0% | [70.0%, 77.7%] | Theory: 74.4% |
| CSPRNG (SecretsProvider) | 74.6% | [70.6%, 78.2%] | Theory: 74.4% |
| DEAD v1.0 (entropy only, no coordination) | 75.4% | [71.4%, 79.0%] | Theory: 74.4% |
| DEAD v1.1 (epoch key coordination) | 0.0% | <0.60% upper (rule of three) | Epoch key coordination |

---

## Raw Output

### Conditions 1–3 (`tests/reproduce_s2_advanced.py`)

```
=== Reproducing S2 Advanced: Constrained Pools & Shared State ===
Configuration: Pool=10.0.1.0/28, Replicas=5, Steps=500
Entropy Source: SecretsProvider (CSPRNG)

--- Condition 1: PRNG (StandardRandomProvider) ---

--- Condition 2: CSPRNG (SecretsProvider) ---
Starting DEAD Server on port 8010...

--- Condition 3: DEAD v1.0 (entropy only, no coordination) ---

=== Condition 1: PRNG (StandardRandomProvider) ===
Config: k=5 replicas, n=9 candidates
Steps: 500
Collisions: 370/500
Collision rate: 74.0%
95% Wilson CI: [70.0%, 77.7%]
Theoretical Birthday bound (k=5, n=9): 74.4%

=== Condition 2: CSPRNG (SecretsProvider) ===
Config: k=5 replicas, n=9 candidates
Steps: 500
Collisions: 373/500
Collision rate: 74.6%
95% Wilson CI: [70.6%, 78.2%]
Theoretical Birthday bound (k=5, n=9): 74.4%

=== Condition 3: DEAD v1.0 (entropy only, no coordination) ===
Config: k=5 replicas, n=9 candidates
Steps: 500
Collisions: 377/500
Collision rate: 75.4%
95% Wilson CI: [71.4%, 79.0%]
Theoretical Birthday bound (k=5, n=9): 74.4%
```

### Condition 4: DEAD v1.1 (`tests/verify_dead_s2_coordination.py`)

```
Starting DEAD Server on port 8005...

=== Evaluating DEAD S2 Mitigation (Coordination) ===
Config: Pool=10.0.1.0/28, Replicas=5, Scope=test-scope-s2
Collision Rate: 0.0% (0/500)
SUCCESS: Coordination Logic Eliminated Collisions!
Epoch Key provided shared permutation, Replica ID provided unique slot.
Collision rate: 0.0% (0/500)
95% upper confidence bound (rule of three): 0.60%
Epoch key coordination bounds true rate below 0.60%
```

---

## Interpretation

- Conditions 1–3 (PRNG, CSPRNG, DEAD v1.0) all produce collision rates within 1.4pp of the theoretical Birthday bound of 74.4% (`1 − (9×8×7×6×5) / 9⁵`). Their three CIs overlap completely ([70.0%, 77.7%], [70.6%, 78.2%], [71.4%, 79.0%]), establishing that collision rate is invariant to entropy quality. Upgrading from a PRNG to a CSPRNG, or routing entropy through the DEAD daemon's EMN, provides no structural relief.
- DEAD v1.0 is the critical intermediate result: it uses the same cryptographic-quality entropy as v1.1 (via the live DEAD daemon and `DeadEntropyProvider`), but with no `coordination_scope` or `replica_id` on the VIPPool instances. Without the epoch key slot assignment, replicas still select independently, and the Birthday Paradox persists at 75.4%.
- DEAD v1.1 achieves 0.0% collisions across all 500 steps by adding the coordination primitive: all replicas fetch the same shared epoch key, producing a deterministic shuffle of the candidate pool, and each selects a unique slot via `int(replica_id) % len(candidates)`. The rule-of-three 95% upper bound (0.60%) bounds the true rate well below 1%.
- The key causal claim for Figure 2 is now fully supported: **governance (epoch key slot assignment), not entropy quality, is what eliminates Birthday Paradox collisions.**

---

## Flags for Paper (Figure 2)

All four required conditions are now present. No outstanding flags.
