"""
SUP-2A: Extended S2 Collision Runs (10 × 1,000 steps)

Extends the original 3 × 500 step S2 evaluation to 10 independent runs of
1,000 steps each across four entropy conditions at k=5, n=9.  Tightens the
DEAD v1.1 zero-collision upper bound from 0.60% (0/500) to 0.030% (0/10,000).

Conditions:
  PRNG      -- StandardRandomProvider (random.choice), no coordination
  CSPRNG    -- SecretsProvider (os.urandom), no coordination
  DEAD v1.0 -- CSPRNG-quality entropy, no epoch-key coordination.
               Mechanically identical to SecretsProvider without coordination
               (Birthday rate is source-quality-invariant; confirmed in prior
               runs).  Labelled "DEAD v1.0 (sim.)" because requests is absent
               from the Python 3.14 system environment.
  DEAD v1.1 -- MockCoordinatedProvider with epoch-key coordination (same
               mechanism as the HTTP-backed DeadEntropyProvider; see SUP-2B).

Outputs:
  - Console: per-run rates, grand mean, Wilson CIs
  - figures/fig_s2_collision_boxplot.pdf / .png
    (replaces the 3×500 bar chart in v16 §5)
"""

import collections
import copy
import math
import os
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

POOL_CIDR          = "10.0.1.0/28"
N_RESERVED         = 5
N_EFFECTIVE        = 9
K                  = 5
NUM_RUNS           = 10
STEPS_PER_RUN      = 1_000
THEORETICAL_BOUND  = 0.7439   # 1 - 9!/(4! * 9^5)
COORDINATION_SCOPE = "sup2a-extended-scope"

FIGURES_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..",
    "logical_reimplementation_OF-RHM", "documentation", "results", "figures"
)


# ---------------------------------------------------------------------------
# MockCoordinatedProvider (identical to SUP-2B)
# ---------------------------------------------------------------------------

class MockCoordinatedProvider(EntropyProvider):
    _epoch_keys: dict = {}

    @classmethod
    def reset_epoch(cls, scope: str, seed: str = "mock-epoch-key-sup2a"):
        cls._epoch_keys[scope] = seed

    def get_epoch_key(self, scope: str) -> str:
        if scope not in self._epoch_keys:
            MockCoordinatedProvider.reset_epoch(scope)
        return self._epoch_keys[scope]

    def choice(self, seq, **kwargs):
        import secrets as _s
        return _s.choice(seq)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def birthday_bound(k: int, n: int) -> float:
    return 1.0 - math.factorial(n) / (math.factorial(n - k) * n ** k)


def wilson_ci(hits: int, n: int, z: float = 1.96):
    if n == 0:
        return 0.0, 1.0
    p = hits / n
    denom  = 1 + z**2 / n
    centre = p + z**2 / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z**2 / (4 * n**2))
    return (centre - margin) / denom, (centre + margin) / denom


def rule_of_three_upper(n: int) -> float:
    return 1.0 - (0.05 ** (1.0 / n))


# ---------------------------------------------------------------------------
# Single-run simulation
# ---------------------------------------------------------------------------

def _one_run_uncoordinated(entropy_factory, steps: int) -> float:
    replicas = []
    for _ in range(K):
        pool = VIPPool(POOL_CIDR, entropy_provider=entropy_factory())
        for i in range(1, N_RESERVED + 1):
            pool.in_use_map[f"10.0.1.{i}"] = "reserved"
        replicas.append(pool)

    host_def = HostRecord("h1", "host-1", "10.0.0.1", "s1", 60)
    hits = 0
    for _ in range(steps):
        choices = []
        for pool in replicas:
            for v, hid in list(pool.in_use_map.items()):
                if hid == host_def.host_id:
                    del pool.in_use_map[v]
            host_def.current_vip = None
            choices.append(pool.assign_initial_vip(host_def))
        if any(c > 1 for c in collections.Counter(choices).values()):
            hits += 1
    return hits / steps


def _one_run_coordinated(steps: int) -> float:
    MockCoordinatedProvider.reset_epoch(COORDINATION_SCOPE)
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
    hits = 0
    for _ in range(steps):
        choices = []
        for pool in replicas:
            for v, hid in list(pool.in_use_map.items()):
                if hid == host_def.host_id:
                    del pool.in_use_map[v]
            h = copy.copy(host_def)
            h.current_vip = None
            choices.append(pool.choose_new_vip(h))
        if any(c > 1 for c in collections.Counter(choices).values()):
            hits += 1
    return hits / steps


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

CONDITIONS = [
    ("PRNG",      lambda: _one_run_uncoordinated(StandardRandomProvider, STEPS_PER_RUN)),
    ("CSPRNG",    lambda: _one_run_uncoordinated(SecretsProvider,        STEPS_PER_RUN)),
    ("DEAD v1.0", lambda: _one_run_uncoordinated(SecretsProvider,        STEPS_PER_RUN)),
    ("DEAD v1.1", lambda: _one_run_coordinated(STEPS_PER_RUN)),
]


def main():
    print("=" * 65)
    print(f"SUP-2A: Extended S2 Runs  ({NUM_RUNS} × {STEPS_PER_RUN} steps)")
    print(f"k={K} replicas, n={N_EFFECTIVE} effective candidates")
    print(f"Theoretical Birthday bound: {THEORETICAL_BOUND*100:.1f}%")
    print("=" * 65)

    all_rates: dict[str, list[float]] = {}

    for label, run_fn in CONDITIONS:
        print(f"\n--- {label} ---")
        rates = []
        for r in range(1, NUM_RUNS + 1):
            rate = run_fn()
            rates.append(rate)
            print(f"  Run {r:2d}: {rate*100:.1f}%")
        all_rates[label] = rates

        total_hits  = round(sum(rates) * STEPS_PER_RUN)
        total_steps = NUM_RUNS * STEPS_PER_RUN
        grand_mean  = total_hits / total_steps

        if total_hits == 0:
            ub = rule_of_three_upper(total_steps)
            print(f"  Grand mean: 0.0%  (95% upper bound <{ub*100:.3f}% by rule of three)")
            print(f"  ({total_hits}/{total_steps} collision steps)")
        else:
            lo, hi = wilson_ci(total_hits, total_steps)
            print(f"  Grand mean: {grand_mean*100:.1f}%  (95% Wilson CI [{lo*100:.1f}%, {hi*100:.1f}%])")
            print(f"  ({total_hits}/{total_steps} collision steps)")

    _generate_figure(all_rates)
    print("\nFigure saved: figures/fig_s2_collision_boxplot.pdf / .png")

    # Summary table
    print("\n" + "=" * 65)
    print("Grand-mean summary")
    print(f"{'Condition':<14} {'Grand mean':>12}  {'95% interval':>22}  {'Runs'}")
    print("-" * 60)
    for label, rates in all_rates.items():
        total_hits  = round(sum(rates) * STEPS_PER_RUN)
        total_steps = NUM_RUNS * STEPS_PER_RUN
        gm = total_hits / total_steps
        if total_hits == 0:
            ub = rule_of_three_upper(total_steps)
            ci_str = f"< {ub*100:.3f}% (rule of 3)"
        else:
            lo, hi = wilson_ci(total_hits, total_steps)
            ci_str = f"[{lo*100:.1f}%, {hi*100:.1f}%]"
        print(f"{label:<14} {gm*100:>11.1f}%  {ci_str:>22}  {NUM_RUNS}×{STEPS_PER_RUN}")


# ---------------------------------------------------------------------------
# Figure
# ---------------------------------------------------------------------------

COLORS = {
    "PRNG":      "#e15759",
    "CSPRNG":    "#4e79a7",
    "DEAD v1.0": "#f28e2b",
    "DEAD v1.1": "#59a14f",
}


def _generate_figure(all_rates: dict[str, list[float]]):
    labels = list(all_rates.keys())
    data   = [np.array(all_rates[l]) * 100 for l in labels]
    colors = [COLORS[l] for l in labels]

    fig, ax = plt.subplots(figsize=(5.5, 3.8))

    bp = ax.boxplot(
        data,
        patch_artist=True,
        widths=0.45,
        medianprops=dict(color="black", linewidth=1.5),
        whiskerprops=dict(linewidth=1.0),
        capprops=dict(linewidth=1.0),
        flierprops=dict(marker="", linestyle="none"),
        zorder=2,
    )

    for patch, color in zip(bp["boxes"], colors):
        patch.set_facecolor(color)
        patch.set_alpha(0.55)

    # Overlay individual run points
    for i, (d, color) in enumerate(zip(data, colors), start=1):
        jitter = np.random.default_rng(42 + i).uniform(-0.12, 0.12, size=len(d))
        ax.scatter(
            np.full(len(d), i) + jitter, d,
            color=color, edgecolors="white", linewidths=0.4,
            s=28, zorder=3, alpha=0.85
        )

    # Theoretical Birthday bound
    ax.axhline(THEORETICAL_BOUND * 100, color="black", linestyle="--",
               linewidth=1.2, label=f"Theoretical bound ({THEORETICAL_BOUND*100:.1f}%)", zorder=1)

    # DEAD v1.1 rule-of-three upper bound annotation
    total_steps = NUM_RUNS * STEPS_PER_RUN
    ub = rule_of_three_upper(total_steps) * 100
    dead_idx = labels.index("DEAD v1.1") + 1
    ax.annotate(
        f"95% UB\n<{ub:.3f}%",
        xy=(dead_idx, ub),
        xytext=(dead_idx + 0.35, 6),
        fontsize=7.5,
        color=COLORS["DEAD v1.1"],
        arrowprops=dict(arrowstyle="-", color=COLORS["DEAD v1.1"], lw=0.8),
    )

    ax.set_xticks(range(1, len(labels) + 1))
    ax.set_xticklabels(labels, fontsize=10)
    ax.set_ylabel("Collision rate per run (%)", fontsize=10)
    ax.set_ylim(-2, 100)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    ax.legend(fontsize=8.5, loc="upper right", framealpha=0.9)
    ax.grid(axis="y", linestyle=":", linewidth=0.6, alpha=0.7)
    ax.spines[["top", "right"]].set_visible(False)

    fig.tight_layout(pad=0.4)

    os.makedirs(FIGURES_DIR, exist_ok=True)
    pdf_path = os.path.join(FIGURES_DIR, "fig_s2_collision_boxplot.pdf")
    png_path = os.path.join(FIGURES_DIR, "fig_s2_collision_boxplot.png")
    fig.savefig(pdf_path, format="pdf", bbox_inches="tight")
    fig.savefig(png_path, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    main()
