"""
Epoch-window tempo experiment: does interval-scale epoch rotation restore
per-interval address churn without reintroducing S2 collisions?

Motivation: in the static /28 regime used for the headline S2 evaluation
(s2_extended_runs.py), the epoch key is fixed for an entire run and the
candidate set never evolves, so each replica deterministically resolves to
the same slot at every draw. Effective address dwell time is therefore
bounded by the epoch window (30 s deployed), not the mutation interval
(1-2 s evaluated). This harness tests the proposed fix: rotate the epoch
key once per mutation step (interval-scale epochs) and measure

  (a) cross-replica collision rate  -- must stay at 0 (disjointness holds
      within each epoch regardless of the key value), and
  (b) per-replica churn rate        -- fraction of consecutive draws where
      a replica's address changed. Static key predicts 0%; per-step
      rotation predicts (n-1)/n = 8/9 ~ 88.9% for n=9 (each new shuffle
      lands the replica's slot on its previous address with prob 1/n),
      i.e. geometric dwell with mean n/(n-1) ~ 1.125 intervals.

Everything else is held identical to s2_extended_runs.py's coordinated
condition (k=5, n=9 effective, /28 pool, 5 reserved, per-step host reset,
10 x 1,000 steps), so the epoch cadence is the only variable.

Conditions:
  STATIC    -- one key per run (replicates the headline configuration)
  ROTATING  -- fresh 128-bit key per step (interval-scale epochs)
"""

import collections
import copy
import math
import os
import secrets
import sys

REPO_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.abspath(REPO_ROOT))

from controller.vip_allocator import VIPPool, HostRecord, EntropyProvider

# ---------------------------------------------------------------------------
# Configuration (identical to s2_extended_runs.py)
# ---------------------------------------------------------------------------

POOL_CIDR          = "10.0.1.0/28"
N_RESERVED         = 5
N_EFFECTIVE        = 9
K                  = 5
NUM_RUNS           = 10
STEPS_PER_RUN      = 1_000
COORDINATION_SCOPE = "epoch-rotation-scope"

THEORETICAL_CHURN  = (N_EFFECTIVE - 1) / N_EFFECTIVE   # 8/9
THEORETICAL_DWELL  = N_EFFECTIVE / (N_EFFECTIVE - 1)   # 9/8 intervals


class MockCoordinatedProvider(EntropyProvider):
    """Same mock as s2_extended_runs.py, plus explicit rotation control."""
    _epoch_keys: dict = {}

    @classmethod
    def rotate(cls, scope: str):
        cls._epoch_keys[scope] = secrets.token_hex(16)

    def get_epoch_key(self, scope: str) -> str:
        if scope not in self._epoch_keys:
            MockCoordinatedProvider.rotate(scope)
        return self._epoch_keys[scope]

    def choice(self, seq, **kwargs):
        return secrets.choice(seq)


def rule_of_three_upper(n: int) -> float:
    return 1.0 - (0.05 ** (1.0 / n))


def wilson_ci(hits: int, n: int, z: float = 1.96):
    p = hits / n
    denom  = 1 + z**2 / n
    centre = p + z**2 / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z**2 / (4 * n**2))
    return (centre - margin) / denom, (centre + margin) / denom


def one_run(rotate_per_step: bool, steps: int):
    """Returns (collision_steps, churn_events, churn_opportunities)."""
    MockCoordinatedProvider.rotate(COORDINATION_SCOPE)
    replicas = []
    for i in range(K):
        pool = VIPPool(
            POOL_CIDR,
            entropy_provider=MockCoordinatedProvider(),
            replica_id=str(i),
            coordination_scope=COORDINATION_SCOPE,
        )
        for j in range(1, N_RESERVED + 1):
            pool.in_use_map[f"10.0.1.{j}"] = "reserved"
        replicas.append(pool)

    host_def = HostRecord("h1", "host-1", "10.0.0.1", "s1", 60)
    prev_vips = [None] * K
    collision_steps = 0
    churn_events = 0
    churn_opportunities = 0

    for _ in range(steps):
        if rotate_per_step:
            MockCoordinatedProvider.rotate(COORDINATION_SCOPE)
        choices = []
        for idx, pool in enumerate(replicas):
            for v, hid in list(pool.in_use_map.items()):
                if hid == host_def.host_id:
                    del pool.in_use_map[v]
            h = copy.copy(host_def)
            h.current_vip = None
            vip = pool.choose_new_vip(h)
            choices.append(vip)
            if prev_vips[idx] is not None:
                churn_opportunities += 1
                if vip != prev_vips[idx]:
                    churn_events += 1
            prev_vips[idx] = vip
        if any(c > 1 for c in collections.Counter(choices).values()):
            collision_steps += 1

    return collision_steps, churn_events, churn_opportunities


def report(label: str, rotate: bool):
    print(f"\n--- {label} ---")
    total_coll, total_churn, total_opp = 0, 0, 0
    churn_rates = []
    for r in range(1, NUM_RUNS + 1):
        coll, churn, opp = one_run(rotate, STEPS_PER_RUN)
        total_coll  += coll
        total_churn += churn
        total_opp   += opp
        churn_rates.append(churn / opp if opp else 0.0)
        print(f"  Run {r:2d}: collisions {coll}/{STEPS_PER_RUN}, "
              f"churn {churn/opp*100:.1f}%")

    total_steps = NUM_RUNS * STEPS_PER_RUN
    print(f"  Collision grand total: {total_coll}/{total_steps}", end="")
    if total_coll == 0:
        print(f"  (95% upper bound <{rule_of_three_upper(total_steps)*100:.3f}% "
              f"by rule of three)")
    else:
        lo, hi = wilson_ci(total_coll, total_steps)
        print(f"  (95% Wilson CI [{lo*100:.1f}%, {hi*100:.1f}%])")

    churn_gm = total_churn / total_opp
    lo, hi = wilson_ci(total_churn, total_opp)
    print(f"  Churn grand mean: {churn_gm*100:.1f}%  "
          f"(95% Wilson CI [{lo*100:.1f}%, {hi*100:.1f}%]; "
          f"{total_churn}/{total_opp} draw pairs)")
    if churn_gm < 1.0 and churn_gm > 0.0:
        print(f"  Implied mean dwell: {1/churn_gm:.3f} intervals "
              f"(theoretical {THEORETICAL_DWELL:.3f})")
    return total_coll, churn_gm


def main():
    print("=" * 65)
    print(f"Epoch-window tempo experiment ({NUM_RUNS} x {STEPS_PER_RUN} steps)")
    print(f"k={K} replicas, n={N_EFFECTIVE} effective candidates")
    print(f"Theoretical churn under per-step rotation: "
          f"{THEORETICAL_CHURN*100:.1f}% (mean dwell {THEORETICAL_DWELL:.3f} intervals)")
    print("=" * 65)

    report("STATIC key per run (headline-configuration replication)", rotate=False)
    report("ROTATING key per step (interval-scale epochs)", rotate=True)


if __name__ == "__main__":
    main()
