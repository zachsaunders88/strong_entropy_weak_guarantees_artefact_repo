"""
SUP-2B: S2 Cross-Replica Collision Rate vs Number of Replicas (k)

Runs S2 collision experiments at k = 2..7 on a constrained /28 pool (n=9 effective
candidates).  Three conditions are evaluated at each k:

  PRNG          -- StandardRandomProvider (random.choice), no coordination
  CSPRNG        -- SecretsProvider (os.urandom), no coordination
  DEAD v1.1     -- Epoch-key coordination (MockCoordinatedProvider), unique
                   replica slot assignment.  The coordination logic is
                   mechanically identical to the HTTP-backed DeadEntropyProvider;
                   the mock replaces the /epoch_key HTTP call with a shared
                   in-memory key so the experiment runs without a live DEAD
                   daemon while preserving the statistical properties under test.

For each k:
  - 1,000 simulation steps (each step: all k replicas independently assign a vIP)
  - Observed collision rate + 95% Wilson CI (or rule-of-three upper bound if 0)
  - Theoretical Birthday bound: P = 1 - n! / ((n-k)! * n^k)

Outputs:
  - Console summary table
  - figures/fig_s2_scaling.pdf  (line plot: k vs collision rate)
  - figures/fig_s2_scaling.png
"""

import collections
import copy
import math
import os
import random
import sys

REPO_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.abspath(REPO_ROOT))

from controller.vip_allocator import (
    VIPPool, HostRecord, StandardRandomProvider, SecretsProvider, EntropyProvider
)

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

POOL_CIDR        = "10.0.1.0/28"   # 14 usable; 5 reserved -> n=9 effective
N_RESERVED       = 5
N_EFFECTIVE      = 9
K_VALUES         = [2, 3, 4, 5, 6, 7]
NUM_STEPS        = 1_000
COORDINATION_SCOPE = "sup2b-scaling-scope"

FIGURES_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..",
    "logical_reimplementation_OF-RHM", "documentation", "results", "figures"
)


# ---------------------------------------------------------------------------
# Mock DEAD v1.1 provider
# ---------------------------------------------------------------------------

class MockCoordinatedProvider(EntropyProvider):
    """
    Simulates DEAD v1.1 epoch-key coordination without an HTTP daemon.

    All instances sharing the same scope see the same epoch key (stored as a
    class-level dict), which is what the real DEAD EpochManager guarantees.
    The coordination logic in VIPPool.choose_new_vip() is unchanged; only
    the transport is replaced by an in-memory lookup.

    entropy.choice() falls back to secrets.choice — the entropy quality is
    immaterial to the S2 collision result (confirmed by the DEAD v1.0 result
    in the paper: identical Birthday rate regardless of entropy quality).
    """
    _epoch_keys: dict = {}

    @classmethod
    def reset_epoch(cls, scope: str, seed: str = "mock-epoch-key-2026"):
        cls._epoch_keys[scope] = seed

    def get_epoch_key(self, scope: str) -> str:
        if scope not in self._epoch_keys:
            MockCoordinatedProvider.reset_epoch(scope)
        return self._epoch_keys[scope]

    def choice(self, seq, **kwargs):
        import secrets as _secrets
        return _secrets.choice(seq)


# ---------------------------------------------------------------------------
# Birthday bound (analytical)
# ---------------------------------------------------------------------------

def birthday_bound(k: int, n: int) -> float:
    """P(at least one collision) for k draws from n slots, with replacement."""
    if k > n:
        return 1.0
    prob_no_collision = math.factorial(n) / (math.factorial(n - k) * n ** k)
    return 1.0 - prob_no_collision


# ---------------------------------------------------------------------------
# Wilson CI
# ---------------------------------------------------------------------------

def wilson_ci(successes: int, n: int, z: float = 1.96):
    if n == 0:
        return 0.0, 1.0
    p = successes / n
    denom  = 1 + z**2 / n
    centre = p + z**2 / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z**2 / (4 * n**2))
    return (centre - margin) / denom, (centre + margin) / denom


def rule_of_three_upper(n: int) -> float:
    """95% one-sided upper bound when 0 events observed in n trials."""
    return 1.0 - (0.05 ** (1.0 / n))


# ---------------------------------------------------------------------------
# Core simulation
# ---------------------------------------------------------------------------

def _run_uncoordinated(k: int, entropy_factory, num_steps: int) -> tuple[int, int]:
    """Run uncoordinated S2 (PRNG or CSPRNG).  Returns (collisions, steps)."""
    replicas = []
    for _ in range(k):
        pool = VIPPool(POOL_CIDR, entropy_provider=entropy_factory())
        for i in range(1, N_RESERVED + 1):
            pool.in_use_map[f"10.0.1.{i}"] = "reserved"
        replicas.append(pool)

    host_def = HostRecord("h1", "host-1", "10.0.0.1", "s1", 60)
    collisions = 0

    for _ in range(num_steps):
        step_choices = []
        for pool in replicas:
            for v, h_id in list(pool.in_use_map.items()):
                if h_id == host_def.host_id:
                    del pool.in_use_map[v]
            host_def.current_vip = None
            vip = pool.assign_initial_vip(host_def)
            step_choices.append(vip)

        counts = collections.Counter(step_choices)
        if any(c > 1 for c in counts.values()):
            collisions += 1

    return collisions, num_steps


def _run_coordinated(k: int, num_steps: int) -> tuple[int, int]:
    """
    Run DEAD v1.1 coordination.  Each replica gets a unique integer replica_id
    (0..k-1) and shares the same coordination_scope.  The MockCoordinatedProvider
    supplies the same epoch key to all replicas, so VIPPool.choose_new_vip()
    performs the same deterministic shuffle and each replica selects a unique slot.
    """
    MockCoordinatedProvider.reset_epoch(COORDINATION_SCOPE)

    replicas = []
    for i in range(k):
        provider = MockCoordinatedProvider()
        pool = VIPPool(
            POOL_CIDR,
            entropy_provider=provider,
            replica_id=str(i),
            coordination_scope=COORDINATION_SCOPE,
        )
        for j in range(1, N_RESERVED + 1):
            pool.in_use_map[f"10.0.1.{j}"] = "reserved"
        replicas.append(pool)

    host_def = HostRecord("h1", "host-1", "10.0.0.1", "s1", 60)
    collisions = 0

    for _ in range(num_steps):
        step_choices = []
        for pool in replicas:
            for v, h_id in list(pool.in_use_map.items()):
                if h_id == host_def.host_id:
                    del pool.in_use_map[v]
            h_clone = copy.copy(host_def)
            h_clone.current_vip = None
            vip = pool.choose_new_vip(h_clone)
            step_choices.append(vip)

        counts = collections.Counter(step_choices)
        if any(c > 1 for c in counts.values()):
            collisions += 1

    return collisions, num_steps


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("=" * 65)
    print("SUP-2B: S2 Collision Scaling Analysis (k = 2..7, n = 9)")
    print(f"Pool: {POOL_CIDR}  |  Effective candidates n = {N_EFFECTIVE}")
    print(f"Steps per condition: {NUM_STEPS}")
    print("=" * 65)

    results = {}   # k -> {label: (rate, ci_lo, ci_hi)}
    theoretical = {}

    for k in K_VALUES:
        theoretical[k] = birthday_bound(k, N_EFFECTIVE)
        results[k] = {}

        print(f"\n--- k = {k} replicas ---")
        print(f"  Theoretical Birthday bound: {theoretical[k]*100:.1f}%")

        # PRNG
        coll, steps = _run_uncoordinated(k, StandardRandomProvider, NUM_STEPS)
        rate = coll / steps
        lo, hi = wilson_ci(coll, steps)
        results[k]["PRNG"] = (rate, lo, hi)
        print(f"  PRNG   : {rate*100:.1f}%  (95% Wilson CI [{lo*100:.1f}%, {hi*100:.1f}%])")

        # CSPRNG
        coll, steps = _run_uncoordinated(k, SecretsProvider, NUM_STEPS)
        rate = coll / steps
        lo, hi = wilson_ci(coll, steps)
        results[k]["CSPRNG"] = (rate, lo, hi)
        print(f"  CSPRNG : {rate*100:.1f}%  (95% Wilson CI [{lo*100:.1f}%, {hi*100:.1f}%])")

        # DEAD v1.1
        coll, steps = _run_coordinated(k, NUM_STEPS)
        rate = coll / steps
        if coll == 0:
            ub = rule_of_three_upper(steps)
            results[k]["DEAD v1.1"] = (0.0, 0.0, ub)
            print(f"  DEAD v1.1: 0.0%  (95% upper bound < {ub*100:.2f}% by rule of three)")
        else:
            lo, hi = wilson_ci(coll, steps)
            results[k]["DEAD v1.1"] = (rate, lo, hi)
            print(f"  DEAD v1.1: {rate*100:.1f}%  (95% Wilson CI [{lo*100:.1f}%, {hi*100:.1f}%])")

    print("\n" + "=" * 65)
    print("Summary table")
    print(f"{'k':>4}  {'Theory':>8}  {'PRNG':>8}  {'CSPRNG':>8}  {'DEAD v1.1':>10}")
    print("-" * 50)
    for k in K_VALUES:
        t = theoretical[k]
        pr  = results[k]["PRNG"][0]
        cs  = results[k]["CSPRNG"][0]
        dv  = results[k]["DEAD v1.1"][0]
        print(f"{k:>4}  {t*100:>7.1f}%  {pr*100:>7.1f}%  {cs*100:>7.1f}%  {dv*100:>9.1f}%")

    _generate_figure(K_VALUES, theoretical, results)
    print("\nFigure saved to figures/fig_s2_scaling.pdf and .png")


# ---------------------------------------------------------------------------
# Figure
# ---------------------------------------------------------------------------

def _generate_figure(k_values, theoretical, results):
    fig, ax = plt.subplots(figsize=(5.5, 3.8))

    k_arr = np.array(k_values)
    theory_arr = np.array([theoretical[k] * 100 for k in k_values])

    prng_rates  = np.array([results[k]["PRNG"][0]   * 100 for k in k_values])
    prng_lo     = np.array([results[k]["PRNG"][1]   * 100 for k in k_values])
    prng_hi     = np.array([results[k]["PRNG"][2]   * 100 for k in k_values])

    csprng_rates = np.array([results[k]["CSPRNG"][0] * 100 for k in k_values])
    csprng_lo    = np.array([results[k]["CSPRNG"][1] * 100 for k in k_values])
    csprng_hi    = np.array([results[k]["CSPRNG"][2] * 100 for k in k_values])

    dead_rates  = np.array([results[k]["DEAD v1.1"][0] * 100 for k in k_values])
    dead_hi     = np.array([results[k]["DEAD v1.1"][2] * 100 for k in k_values])

    # Theoretical bound
    ax.plot(k_arr, theory_arr, color="black", linestyle="--", linewidth=1.5,
            label="Theoretical Birthday bound", zorder=4)

    # PRNG observed
    ax.plot(k_arr, prng_rates, color="#e15759", marker="o", markersize=5,
            linewidth=1.4, label="PRNG (observed)", zorder=3)
    ax.fill_between(k_arr, prng_lo, prng_hi, color="#e15759", alpha=0.18, zorder=2)

    # CSPRNG observed
    ax.plot(k_arr, csprng_rates, color="#4e79a7", marker="s", markersize=5,
            linewidth=1.4, label="CSPRNG (observed)", zorder=3)
    ax.fill_between(k_arr, csprng_lo, csprng_hi, color="#4e79a7", alpha=0.18, zorder=2)

    # DEAD v1.1 — flat at zero with upper-bound error bars
    ax.plot(k_arr, dead_rates, color="#59a14f", marker="^", markersize=5,
            linewidth=1.4, label="DEAD v1.1 (epoch-key)", zorder=5)
    ax.errorbar(k_arr, dead_rates,
                yerr=[np.zeros(len(k_values)), dead_hi],
                fmt="none", color="#59a14f", capsize=4, linewidth=1.0, zorder=5)

    ax.set_xlabel("Number of replicas $k$", fontsize=11)
    ax.set_ylabel("Collision rate (%)", fontsize=11)
    ax.set_xticks(k_values)
    ax.set_ylim(-3, 105)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    ax.legend(fontsize=8.5, loc="upper left", framealpha=0.9)
    ax.grid(axis="y", linestyle=":", linewidth=0.6, alpha=0.7)
    ax.spines[["top", "right"]].set_visible(False)

    fig.tight_layout(pad=0.4)

    os.makedirs(FIGURES_DIR, exist_ok=True)
    pdf_path = os.path.join(FIGURES_DIR, "fig_s2_scaling.pdf")
    png_path = os.path.join(FIGURES_DIR, "fig_s2_scaling.png")
    fig.savefig(pdf_path, format="pdf", bbox_inches="tight")
    fig.savefig(png_path, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    main()
