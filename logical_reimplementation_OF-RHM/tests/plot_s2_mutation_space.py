"""
S2 against mutation-space size on both axes (EV-19).

The uncoordinated collision rate is predicted by the independent-draw
expression P(n, k) = 1 - n! / ((n-k)! n^k), about k(k-1) / 2n for n >> k,
whatever the axis. The figure tests that prediction rather than presenting a
second case study: IP-axis measurements (E5, n = 9 to 249) and port-axis
measurements (E21, n = 9 to 28,232, the Linux default ephemeral range) on one
curve, with DEAD v1.1 (persistent state) and DEAD v2.0 for reference. Below
the capacity bound n < k(m+T) no key-only scheme reaches zero. v2.0 results
of exactly zero are drawn on the floor line.

Controller defaults throughout: k = 5, m = 1, T = 2, one key per interval,
asynchronous timing; collision = fraction of time any address is held twice.

  python3 tests/plot_s2_mutation_space.py
Writes documentation/results/figures/fig_s2_mutation_space.{pdf,png} and a
copy of the PDF in the journal figures directory.
"""

import json
import math
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "..", "documentation", "results")
FIG_DIRS = [os.path.join(RESULTS, "figures")]

K, M, T = 5, 1, 2
BOUND = K * (M + T)
FLOOR = 1e-3                      # % ; zero results are drawn here
MARKS = [(249, "/24"), (16379, "IANA dynamic\n(49157-65535)"), (28232, "Linux ephemeral"), (65534, "/16")]


def birthday(n, k=K):
    if k > n:
        return 1.0
    return 1.0 - math.prod((n - i) / n for i in range(k))


def series(groups, group, strategy, axis, **extra):
    out = []
    for r in groups.get(group, []):
        c = r["config"]
        if c["strategy"] != strategy or (c["m"], c["T"], c["k"], c["epoch"]) != (M, T, K, 1):
            continue
        if c.get("axis", "ip") != axis or any(c.get(k) != v for k, v in extra.items()):
            continue
        if "q_factor" in c or "jitter_frac" in c:
            continue
        s = r["summary"]["collision"]
        out.append((c["n"], s["mean"] * 100, s["lo"] * 100, s["hi"] * 100))
    return sorted(out)


def main():
    with open(os.path.join(RESULTS, "s2_local_state_divergence.json")) as f:
        groups = json.load(f)["groups"]
    if not groups.get("E21"):
        raise SystemExit("Run s2_local_state_divergence.py --group E21 first.")
    fig, ax = plt.subplots(figsize=(8.0, 4.6))
    dense = np.unique(np.geomspace(9, 65534, 400).round().astype(int))
    ax.plot(dense, [birthday(n) * 100 for n in dense], color="black", lw=1.3,
            label=r"$P(n,k)=1-\frac{n!}{(n-k)!\,n^k}$, $k=5$")
    ax.plot(dense, [min(100, K * (K - 1) / (2 * n) * 100) for n in dense], color="black", lw=0.9,
            ls=":", label=r"$k(k-1)/2n$")
    ax.axvspan(8.5, BOUND, color="#bab0ac", alpha=0.25, lw=0)
    ax.text(BOUND * 0.97, 1.6e-3, f"$n<k(m+T)={BOUND}$", fontsize=7, rotation=90, ha="right", va="bottom",
            color="#4a4a4a")

    styles = [
        ("E21", "uncoordinated", "port", {}, "Uncoordinated, port", "#e15759", "o", "#e15759"),
        ("E21", "dead_v1_1", "port", {}, "DEAD v1.1, port", "#f28e2b", "s", "#f28e2b"),
        ("E21", "dead_v2", "port", dict(swaps=None), "DEAD v2.0, port", "#59a14f", "^", "#59a14f"),
        ("E5", "uncoordinated", "ip", {}, "Uncoordinated, IP", "#7a1f20", "o", "none"),
        ("E5", "dead_v1_1", "ip", {}, "DEAD v1.1, IP", "#8a4a0f", "s", "none"),
        ("E6", "dead_v2", "ip", dict(swaps=None), "DEAD v2.0, IP", "#2c5a26", "^", "none"),
    ]
    for group, strategy, axis, extra, label, colour, marker, face in styles:
        pts = series(groups, group, strategy, axis, **extra)
        if not pts:
            continue
        ns = np.array([p[0] for p in pts])
        mean = np.array([max(p[1], FLOOR) for p in pts])
        lo = np.array([max(p[2], FLOOR) for p in pts])
        hi = np.array([max(p[3], FLOOR) for p in pts])
        ax.errorbar(ns, mean, yerr=[mean - lo, hi - mean], fmt=marker, ms=4.5 if face != "none" else 7.5,
                    color=colour,
                    mfc=face, mew=1.1, elinewidth=0.8, capsize=0, label=label, zorder=3)
    ax.axhline(FLOOR, color="#79706e", lw=0.6, ls="--")
    ax.text(70000, FLOOR * 1.15, "0 observed", fontsize=7, ha="right", va="bottom", color="#4a4a4a")
    for n, text in MARKS:
        ax.axvline(n, color="#bab0ac", lw=0.6, ls="-", zorder=0)
        right_edge = n > 50000
        ax.text(n * (0.96 if right_edge else 1.04), 0.0016, text, fontsize=7, rotation=90, va="bottom",
                ha="right" if right_edge else "left", color="#4a4a4a")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(8.5, 70000)
    ax.set_ylim(FLOOR * 0.7, 120)
    ax.set_xlabel("Mutation-space size $n$ (addresses or ports)", fontsize=10)
    ax.set_ylabel("Time with a collision (%)", fontsize=10)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:g}%"))
    ax.grid(axis="y", which="major", ls=":", lw=0.6, alpha=0.7)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(fontsize=7.5, loc="upper right", ncol=2, framealpha=0.95, bbox_to_anchor=(0.97, 0.99))
    fig.tight_layout(pad=0.4)
    for d in FIG_DIRS:
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "fig_s2_mutation_space.pdf")
        fig.savefig(p, bbox_inches="tight")
        print(f"Wrote {os.path.relpath(p)}")
    fig.savefig(os.path.join(FIG_DIRS[0], "fig_s2_mutation_space.png"), dpi=170, bbox_inches="tight")


if __name__ == "__main__":
    main()
