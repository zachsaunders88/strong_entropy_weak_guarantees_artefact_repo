"""
Attacker-advantage heatmap (journal Fig. fig:heatmap, EV-17).

Successor to the camera-ready's figures/generate_heatmap.py (frozen), which
baked in the old S3 DEAD value and had no v2.0 column. Rows and regimes follow
the EV-2 and EV-16 decisions: S2 under persistent replica-local state and
asynchronous timing at the controller defaults (k=5, m=1, T=2, one key per
interval) at n=9 and n=25; S3 at the deployed I = 30 s. S2 and S3 cells are
read from the result JSON, so they cannot drift from the experiments.

Cells (attacker advantage, %):
  S1  prediction accuracy (camera-ready S1; E11 for the seed cost)
  S2  time with a collision, E5 (uncoordinated, v1.1) and E6 (v2.0)
  S3  hit probability at +-10 ms, I = 30 s: E9 (shared poll: v1.0, v1.1) and
      E10 per-host firing, R = I/4 (v2.0); PRNG/CSPRNG from the 1.3 ms OS-timer
      noise (erf model, ~100%)
  S4d clone collision: PRNG 100 (S4a replay), CSPRNG and v1.0 11.0 (S2 rate of
      two diverged uncoordinated clones); v1.1 not measured (clones share
      replica_id); v2.0 with leased lanes, 0 after fork detection (E7)
  S5  fault signalled, categorical as in Table tab:summary: CSPRNG silent,
      v1.0/v1.1 on the allocation path only, v2.0 every modelled fault except
      an unpinned static split (E8)

  python3 tests/plot_attacker_heatmap.py
Writes documentation/results/figures/fig_attacker_heatmap.pdf and
documentation/results/figures/fig_attacker_heatmap.{pdf,png}.
"""

import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.colors as mcolors
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "..", "documentation", "results")
FIG_DIRS = [os.path.join(RESULTS, "figures")]

COLS = ["PRNG", "CSPRNG", "DEAD\nv1.0", "DEAD\nv1.1", "DEAD\nv2.0"]


def s2_cells(n):
    """Uncoordinated (PRNG, CSPRNG, v1.0), v1.1 and v2.0 collision time, %."""
    with open(os.path.join(RESULTS, "s2_local_state_divergence.json")) as f:
        groups = json.load(f)["groups"]

    def find(group, strategy, **extra):
        for row in groups[group]:
            c = row["config"]
            if (c["strategy"], c["n"], c["k"], c["m"], c["T"], c["epoch"]) == (strategy, n, 5, 1, 2, 1) \
                    and all(c.get(k) == v for k, v in extra.items()) and "axis" not in c:
                return row["summary"]["collision"]["mean"] * 100
        raise KeyError(f"{group} {strategy} n={n}")

    unc = find("E5", "uncoordinated")
    return [unc, unc, unc, find("E5", "dead_v1_1"), find("E6", "dead_v2", swaps=None)]


def s3_cells():
    with open(os.path.join(RESULTS, "s3_scheduler_model.json")) as f:
        shared = json.load(f)["results"]["30"]["hit_10ms"]["mean"] * 100
    with open(os.path.join(RESULTS, "s3_tick_leakage_per_host.json")) as f:
        per_host = json.load(f)["results"]["1"]["hit_10ms"]["mean"] * 100
    return [100, 100, shared, shared, per_host]


def build():
    rows = [
        ("S1  Boot starvation\n(prediction accuracy)", [100, 0, 0, 0, 0]),
        ("S2  Replica collision, $n=9$\n(time with a collision)", s2_cells(9)),
        ("S2  Replica collision, $n=25$\n(time with a collision)", s2_cells(25)),
        ("S3  Schedule leakage\n(hit prob., ±10 ms, $I$ = 30 s)", s3_cells()),
        ("S4d  Clone collision\n(time with a collision)", [100, 11.0, 11.0, np.nan, 0.0]),
        # S5 isn't a rate: 100 = silent, 50 = allocation path only, 0 = signalled
        ("S5  Silent fallback\n(fault signalled?)", [np.nan, 100, 50, 50, 0]),
    ]
    # v2.0 below the capacity bound (S2, n=9), v2.0's S4d after fork detection,
    # v2.0's S5 exception (unpinned static split)
    marks = {(1, 4): "†", (4, 4): "‡", (5, 4): "§"}
    texts = {(4, 1): "11.0%", (4, 2): "11.0%", (4, 3): "Not\nmeasured", (5, 1): "No", (5, 2): "Allocation\nonly",
             (5, 3): "Allocation\nonly", (5, 4): "Yes"}
    return rows, marks, texts


def label(val):
    if val == 0:
        return "0%"
    if val < 10:
        return f"{val:.2f}%" if val < 1 else f"{val:.1f}%"
    if abs(val - round(val)) < 0.05:
        return f"{val:.0f}%"
    return f"{val:.1f}%"


def plot(rows, marks, texts):
    teal, coral, mid, na = "#009E73", "#D55E00", "#F5F5F5", "#D9D9D9"
    cmap = LinearSegmentedColormap.from_list("teal_coral", [(0.0, teal), (0.5, mid), (1.0, coral)], N=256)
    norm = mcolors.Normalize(vmin=0, vmax=100)
    nrows, ncols = len(rows), len(COLS)
    fig, (cax, ax) = plt.subplots(2, 1, figsize=(8.2, 5.4),
                                  gridspec_kw={"height_ratios": [0.045, 1], "hspace": 0.18})
    for r, (_, vals) in enumerate(rows):
        for c, val in enumerate(vals):
            if np.isnan(val):
                color, text, tcolor, fw, fs = na, texts.get((r, c), "N/A"), "#555555", "normal", "italic"
            else:
                color = cmap(norm(val))
                text = texts.get((r, c), label(val)) + marks.get((r, c), "")
                lum = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
                tcolor, fw, fs = ("white" if lum < 0.55 else "#222222"), "bold", "normal"
            ax.add_patch(plt.Rectangle([c, nrows - 1 - r], 1, 1, facecolor=color, edgecolor="white",
                                       linewidth=1.5))
            ax.text(c + 0.5, nrows - 1 - r + 0.5, text, ha="center", va="center", fontsize=10,
                    fontweight=fw, fontstyle=fs, color=tcolor)
    ax.set_xlim(0, ncols)
    ax.set_ylim(0, nrows)
    ax.set_xticks(np.arange(ncols) + 0.5)
    ax.set_xticklabels(COLS, fontsize=10)
    ax.set_yticks(np.arange(nrows) + 0.5)
    ax.set_yticklabels([name for name, _ in rows][::-1], fontsize=9, ha="right", va="center")
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    cb = plt.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), cax=cax, orientation="horizontal")
    cb.set_label("Attacker advantage (%)", labelpad=6, fontsize=9)
    cb.set_ticks([0, 25, 50, 75, 100])
    cb.set_ticklabels(["0% (mitigated)", "25%", "50%", "75%", "100% (full)"])
    cb.ax.xaxis.set_ticks_position("top")
    cb.ax.tick_params(labelsize=8)
    paths = []
    for d in FIG_DIRS:
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "fig_attacker_heatmap.pdf")
        fig.savefig(p, bbox_inches="tight", dpi=300)
        paths.append(p)
    fig.savefig(os.path.join(FIG_DIRS[0], "fig_attacker_heatmap.png"), bbox_inches="tight", dpi=200)
    plt.close(fig)
    return paths


if __name__ == "__main__":
    rows, marks, texts = build()
    for name, vals in rows:
        print(f"{name.splitlines()[0]:36s} " + "  ".join(f"{v:7.2f}" for v in vals))
    for p in plot(rows, marks, texts):
        print(f"Wrote {os.path.relpath(p)}")
