"""
Figure for the S2 pool-size sweep (group E5 of s2_local_state_divergence.py).

Panel (a) places three strategies against the capacity bound floor(n/k) >= m+T
at the controller defaults (k=5, m=1, T=2, one key per interval, asynchronous
timing): uncoordinated replicas, DEAD v1.1 as published with persistent local
state, and DEAD v2.0 drifting lanes as implemented in controller/. The
independent-draw birthday bound is drawn for reference. Panel (b) shows what
v2.0 pays near the bound: draws that break the reuse window, and mutations
that fail and leave the host in place.

Reads groups E5 (uncoordinated, v1.1) and E6 (v2.0) from
documentation/results/s2_local_state_divergence.json; run
`python3 tests/s2_local_state_divergence.py --group E5` and `--group E6` first.

Outputs:
  documentation/results/figures/fig_s2_pool_size_sweep.pdf
  documentation/results/figures/fig_s2_pool_size_sweep.png
"""

import json
import math
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HERE = os.path.dirname(__file__)
RESULTS_PATH = os.path.join(HERE, "..", "documentation", "results", "s2_local_state_divergence.json")
FIGURES_DIR = os.path.join(HERE, "..", "documentation", "results", "figures")

K, M, T = 5, 1, 2
BOUND = K * (M + T)            # smallest n with floor(n/k) >= m+T
TICKS = (9, 15, 25, 50, 100, 249)

SERIES = (
    ("uncoordinated", "Uncoordinated",                      "#e15759", "o"),
    ("dead_v1_1",     "DEAD v1.1 (persistent local state)", "#f28e2b", "s"),
    ("dead_v2",       "DEAD v2.0 (drifting lanes)",         "#59a14f", "^"),
)


def birthday(n, k):
    """Probability that k independent uniform draws from n are not all distinct."""
    if k > n:
        return 1.0
    return 1.0 - math.prod((n - i) / n for i in range(k))


def load_sweep():
    with open(RESULTS_PATH) as f:
        groups = json.load(f)["groups"]
    if not groups.get("E5") or not groups.get("E6"):
        raise SystemExit("Need E5 and E6 results; run s2_local_state_divergence.py --group E5 and --group E6.")
    by_strategy = {}
    for row in groups["E5"]:
        if row["config"]["strategy"] in ("uncoordinated", "dead_v1_1"):
            by_strategy.setdefault(row["config"]["strategy"], []).append(row)
    sizes = {r["config"]["n"] for r in groups["E5"]}
    for row in groups["E6"]:
        c = row["config"]
        if (c["m"], c["T"], c["swaps"], c.get("q_factor")) == (M, T, None, None) and c["n"] in sizes:
            by_strategy.setdefault("dead_v2", []).append(row)
    for series in by_strategy.values():
        series.sort(key=lambda r: r["config"]["n"])
    return by_strategy


def _column(rows, metric, field="mean"):
    return np.array([r["summary"][metric][field] * 100 for r in rows])


def _shade_bound(ax, n_min, label_y):
    ax.axvspan(n_min * 0.97, BOUND, color="#bab0ac", alpha=0.25, linewidth=0, zorder=0)
    ax.axvline(BOUND, color="#79706e", linestyle=":", linewidth=1.0, zorder=1)
    ax.text(math.sqrt(n_min * BOUND), label_y, f"$n < k(m+T) = {BOUND}$", ha="center",
            va="top", fontsize=8, color="#4a4a4a")


def _style(ax):
    ax.set_xscale("log")
    ax.set_xticks(TICKS)
    ax.set_xticklabels([str(t) for t in TICKS])
    ax.xaxis.set_minor_formatter(plt.NullFormatter())
    ax.set_xlabel("Pool size $n$ (addresses)", fontsize=11)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    ax.grid(axis="y", linestyle=":", linewidth=0.6, alpha=0.7)
    ax.spines[["top", "right"]].set_visible(False)


def plot(by_strategy):
    n_values = np.array([r["config"]["n"] for r in by_strategy["uncoordinated"]])
    fig, (ax_c, ax_cost) = plt.subplots(1, 2, figsize=(9.5, 3.8),
                                        gridspec_kw=dict(width_ratios=(1.35, 1)))

    # (a) Collision rate.
    _shade_bound(ax_c, n_values.min(), 88)
    dense = np.unique(np.geomspace(n_values.min(), n_values.max(), 200).round().astype(int))
    ax_c.plot(dense, [birthday(n, K) * 100 for n in dense], color="black", linestyle="--",
              linewidth=1.2, label="Birthday bound (independent draws)", zorder=2)
    for strategy, label, colour, marker in SERIES:
        rows = by_strategy[strategy]
        ns = [r["config"]["n"] for r in rows]
        ax_c.plot(ns, _column(rows, "collision"), color=colour, marker=marker, markersize=4.5,
                  linewidth=1.4, label=label, zorder=3)
        ax_c.fill_between(ns, _column(rows, "collision", "lo"), _column(rows, "collision", "hi"),
                          color=colour, alpha=0.18, linewidth=0, zorder=2)
    ax_c.set_ylim(-3, 90)
    ax_c.set_ylabel("Time with a collision (%)", fontsize=11)
    ax_c.set_title("(a) Collision rate", fontsize=10)
    ax_c.legend(fontsize=8, loc="upper right", framealpha=0.9)
    _style(ax_c)

    # (b) What v2.0 pays instead.
    rows = by_strategy["dead_v2"]
    ns = [r["config"]["n"] for r in rows]
    _shade_bound(ax_cost, n_values.min(), 70)
    for metric, label, colour, marker in (
        ("reuse_viol", "Reuse-window violations", "#4e79a7", "D"),
        ("failure",    "Failed mutations",        "#b07aa1", "v"),
    ):
        ax_cost.plot(ns, _column(rows, metric), color=colour, marker=marker, markersize=4.5,
                     linewidth=1.4, label=label, zorder=3)
        ax_cost.fill_between(ns, _column(rows, metric, "lo"), _column(rows, metric, "hi"),
                             color=colour, alpha=0.18, linewidth=0, zorder=2)
    ax_cost.set_ylim(-3, 72)
    ax_cost.set_ylabel("DEAD v2.0 draws (%)", fontsize=11)
    ax_cost.set_title("(b) DEAD v2.0 cost", fontsize=10)
    ax_cost.legend(fontsize=8, loc="upper right", framealpha=0.9)
    _style(ax_cost)

    fig.tight_layout(pad=0.4)
    os.makedirs(FIGURES_DIR, exist_ok=True)
    pdf_path = os.path.join(FIGURES_DIR, "fig_s2_pool_size_sweep.pdf")
    png_path = os.path.join(FIGURES_DIR, "fig_s2_pool_size_sweep.png")
    fig.savefig(pdf_path, format="pdf", bbox_inches="tight")
    fig.savefig(png_path, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    return pdf_path, png_path


if __name__ == "__main__":
    for path in plot(load_sweep()):
        print(f"Wrote {os.path.relpath(path)}")
