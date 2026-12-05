"""
S2 collision rate against replica count k at n = 9 (journal fig_s2_scaling, EV-4).

Successor to the figure from s2_collision_scaling.py (SUP-2B), which was cut
from the camera-ready for space and stored no data. Reads group E22 of
s2_local_state_divergence.py (10 seeded runs per point):

  published harness   lockstep, host reset before each draw (as SUP-2B):
                      uncoordinated against the birthday bound, DEAD v1.1 at 0
  deployed regime     persistent replica-local state, asynchronous timing,
                      T = 2, one key per interval: uncoordinated, DEAD v1.1,
                      DEAD v2.0

The shaded region is k > n / (m + T) = 3, where the capacity bound rules out
zero collisions for any key-only scheme in the deployed regime.

  python3 tests/plot_s2_scaling.py
Writes documentation/results/figures/fig_s2_scaling.{pdf,png} and the journal
figures copy.
"""

import json
import math
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "..", "documentation", "results")
FIG_DIRS = [os.path.join(RESULTS, "figures")]
N, M, T = 9, 1, 2


def birthday(n, k):
    if k > n:
        return 1.0
    return 1.0 - math.prod((n - i) / n for i in range(k))


def pick(rows, mode, strategy):
    pts = []
    for r in rows:
        c = r["config"]
        if c["mode"] == mode and c["strategy"] == strategy:
            s = r["summary"]["collision"]
            pts.append((c["k"], s["mean"] * 100, s["lo"] * 100, s["hi"] * 100))
    return sorted(pts)


def main():
    with open(os.path.join(RESULTS, "s2_local_state_divergence.json")) as f:
        rows = json.load(f)["groups"].get("E22")
    if not rows:
        raise SystemExit("Run s2_local_state_divergence.py --group E22 first.")
    fig, ax = plt.subplots(figsize=(7.2, 4.2))
    ks = list(range(2, 8))
    bound_k = N / (M + T)
    # k is discrete: k = 3 still meets floor(n/k) >= m+T, so shade from 3.5.
    ax.axvspan(bound_k + 0.5, 7.4, color="#bab0ac", alpha=0.25, lw=0)
    ax.text((bound_k + 0.5 + 7.4) / 2, 95, f"$k > n/(m+T) = {bound_k:g}$", ha="center", fontsize=8,
            color="#4a4a4a")
    ax.plot(ks, [birthday(N, k) * 100 for k in ks], color="black", ls="--", lw=1.2,
            label="Birthday bound (independent draws)")
    styles = [
        ("sync", "uncoordinated", "Uncoordinated, published harness", "#e15759", "o", "none", "-"),
        ("sync", "dead_v1_1", "DEAD v1.1, published harness", "#f28e2b", "s", "none", "-"),
        ("async", "uncoordinated", "Uncoordinated, deployed regime", "#e15759", "o", "#e15759", "-"),
        ("async", "dead_v1_1", "DEAD v1.1, deployed regime", "#f28e2b", "s", "#f28e2b", "-"),
        ("async", "dead_v2", "DEAD v2.0, deployed regime", "#59a14f", "^", "#59a14f", "-"),
    ]
    for mode, strategy, label, colour, marker, face, ls in styles:
        pts = pick(rows, mode, strategy)
        if not pts:
            continue
        k = [p[0] for p in pts]
        ax.plot(k, [p[1] for p in pts], color=colour, marker=marker, mfc=face, ms=5, lw=1.2, ls=ls,
                label=label, zorder=3)
        ax.fill_between(k, [p[2] for p in pts], [p[3] for p in pts], color=colour, alpha=0.15, lw=0)
    ax.set_xlim(1.6, 7.4)
    ax.set_ylim(-3, 100)
    ax.set_xticks(ks)
    ax.set_xlabel("Replicas $k$ ($n = 9$)", fontsize=10)
    ax.set_ylabel("Collision rate (%)", fontsize=10)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    ax.grid(axis="y", ls=":", lw=0.6, alpha=0.7)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(fontsize=7.5, loc="upper left", framealpha=0.9)
    fig.tight_layout(pad=0.4)
    for d in FIG_DIRS:
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "fig_s2_scaling.pdf")
        fig.savefig(p, bbox_inches="tight")
        print(f"Wrote {os.path.relpath(p)}")
    fig.savefig(os.path.join(FIG_DIRS[0], "fig_s2_scaling.png"), dpi=170, bbox_inches="tight")


if __name__ == "__main__":
    main()
