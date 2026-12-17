"""
Generate the two Section 4 architectural diagrams for DEAD v2.0:
  1. DEAD_Architecture_v2.pdf (DA-1)
  2. fig_drifting_lanes.pdf (DA-10)
"""

import os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch, Rectangle

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
OUT_DIR = os.path.join(HERE, "..", "documentation", "results", "figures")

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["DejaVu Sans", "Helvetica", "Arial"],
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "mathtext.default": "regular",
})


def box(ax, x, y, w, h, title, subtitle="", fc="#ffffff", ec="#334155",
        lw=1.3, title_size=8.3, sub_size=6.4, title_color="#0f172a",
        sub_color="#334155", ls="-", pad=0.06, title_y=0.68, sub_y=0.28, zorder=3):
    patch = FancyBboxPatch(
        (x, y), w, h,
        boxstyle=f"round,pad={pad},rounding_size=0.14",
        facecolor=fc, edgecolor=ec, linewidth=lw, linestyle=ls, zorder=zorder,
    )
    ax.add_patch(patch)
    cx = x + w / 2
    if subtitle:
        ax.text(cx, y + h * title_y, title, ha="center", va="center",
                fontsize=title_size, fontweight="bold", color=title_color, zorder=zorder + 1)
        ax.text(cx, y + h * sub_y, subtitle, ha="center", va="center",
                fontsize=sub_size, color=sub_color, zorder=zorder + 1, linespacing=1.28)
    else:
        ax.text(cx, y + h * 0.5, title, ha="center", va="center",
                fontsize=title_size, fontweight="bold", color=title_color, zorder=zorder + 1)
    return patch


def arrow(ax, x0, y0, x1, y1, color="#475569", lw=1.2, ls="-", rad=0.0,
          label="", lx=None, ly=None, lsize=6.3, lcolor=None, ha="center", va="center",
          style="-|>", ms=9.5, zorder=4):
    arr = FancyArrowPatch(
        (x0, y0), (x1, y1),
        arrowstyle=style,
        mutation_scale=ms,
        linewidth=lw,
        linestyle=ls,
        color=color,
        connectionstyle=f"arc3,rad={rad}",
        zorder=zorder,
    )
    ax.add_patch(arr)
    if label:
        tx = (x0 + x1) / 2 if lx is None else lx
        ty = (y0 + y1) / 2 if ly is None else ly
        ax.text(tx, ty, label, ha=ha, va=va, fontsize=lsize,
                color=lcolor or color, zorder=zorder + 2,
                bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="none", alpha=0.92))


def poly_arrow(ax, pts, color="#475569", lw=1.2, ls="-", label="", lx=None, ly=None,
               lsize=6.2, lcolor=None, ha="center", va="center", ms=9.0, zorder=4):
    xs, ys = zip(*pts)
    ax.plot(xs[:-1], ys[:-1], color=color, lw=lw, ls=ls, zorder=zorder, solid_capstyle="round")
    arr = FancyArrowPatch(
        pts[-2], pts[-1],
        arrowstyle="-|>",
        mutation_scale=ms,
        linewidth=lw,
        linestyle=ls,
        color=color,
        zorder=zorder,
    )
    ax.add_patch(arr)
    if label:
        ax.text(lx, ly, label, ha=ha, va=va, fontsize=lsize,
                color=lcolor or color, zorder=zorder + 2,
                bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="none", alpha=0.92))


def build_dead_v2_arch():
    fig, ax = plt.subplots(figsize=(11.4, 5.8))
    ax.set_xlim(0, 17.6)
    ax.set_ylim(0, 8.6)
    ax.axis("off")

    # Outer process boundary: DEAD v2.0 Daemon (left)
    dead_outer = FancyBboxPatch(
        (0.25, 0.30), 9.15, 7.95,
        boxstyle="round,pad=0.06,rounding_size=0.18",
        facecolor="#f8fafc", edgecolor="#3b6ea5", linewidth=1.4, linestyle="--", zorder=1,
    )
    ax.add_patch(dead_outer)
    ax.text(0.48, 8.02, "DEAD v2.0 Process  (:8000, per-host / per-scope sidecar)",
            ha="left", va="center", fontsize=8.6, fontweight="bold", color="#1e3a5f")

    # HTTP server bar across top of DEAD
    box(ax, 0.55, 6.72, 8.55, 0.98,
        "HTTP Server  (FastAPI  ·  :8000)",
        "/entropy   /entropy_int   /epoch_key   /epoch_keys\n/lane_lease   /lane_lease/renew   /lane_lease/release   /health   /status",
        fc="#ffffff", ec="#2b5c8f", lw=1.4, title_size=8.6, sub_size=6.4, title_y=0.74, sub_y=0.30)

    # Three internal subsystems inside DEAD
    box(ax, 0.55, 4.10, 2.55, 1.65,
        "Entropy Mixing\nNetwork (EMN)",
        "32-B state · HKDF-SHA256\nHMAC-SHA256\nInternal state lock",
        fc="#fffbeb", ec="#c27803", lw=1.3, title_size=8.0, sub_size=6.3, title_y=0.72, sub_y=0.27)

    box(ax, 3.45, 4.10, 2.65, 1.65,
        "EpochKeyService",
        "Clock-aligned [eL, (e+1)L)\nHMAC-SHA256(secret, scope||e)\nReplicable (shared secret)",
        fc="#f5f3ff", ec="#6d28d9", lw=1.3, title_size=8.0, sub_size=6.2, title_y=0.76, sub_y=0.32)

    box(ax, 6.45, 4.10, 2.65, 1.65,
        "LaneLeaseTable",
        "TTL 90 s · stale 10 s\nMonotonic counter (fork det.)\nSingle authority + restart grace",
        fc="#ecfdf5", ec="#047857", lw=1.3, title_size=8.0, sub_size=6.2, title_y=0.76, sub_y=0.32)

    # Reseeder & DEAD /health beneath EMN
    box(ax, 0.55, 1.98, 2.55, 1.28,
        "Reseeder Thread",
        "100 ms + 20% jitter\nAlive / stale (>0.6 s) state",
        fc="#fffbeb", ec="#c27803", lw=1.2, title_size=8.0, sub_size=6.3, title_y=0.72, sub_y=0.30)

    box(ax, 3.60, 1.98, 3.20, 1.28,
        "DEAD /health",
        "200 healthy / 503 degraded\ndead_health on entropy & key replies",
        fc="#fef2f2", ec="#b91c1c", lw=1.2, title_size=8.0, sub_size=5.9, title_y=0.72, sub_y=0.30)

    # OS Kernel Entropy Source (bottom)
    box(ax, 0.55, 0.54, 6.15, 0.88,
        "OS Kernel CSPRNG  (os.urandom)",
        "Initial 32-B seed · per-call freshness u · periodic reseed bytes",
        fc="#f1f5f9", ec="#475569", lw=1.2, ls=":", title_size=8.1, sub_size=6.4, title_y=0.70, sub_y=0.28)

    # Controller Process boundary (right)
    ctrl_outer = FancyBboxPatch(
        (10.65, 0.30), 6.70, 7.95,
        boxstyle="round,pad=0.06,rounding_size=0.18",
        facecolor="#f8fafc", edgecolor="#334155", linewidth=1.4, linestyle="--", zorder=1,
    )
    ax.add_patch(ctrl_outer)
    ax.text(10.88, 8.02, "OF-RHM Controller Replica  (:8080)",
            ha="left", va="center", fontsize=8.6, fontweight="bold", color="#1e293b")

    # Controller internals (leave right channel x=16.05..17.25 for clean vertical routing!)
    ctrl_w = 5.05
    ctrl_x = 10.95
    box(ax, ctrl_x, 6.42, ctrl_w, 1.28,
        "DeadEntropyProvider",
        "HTTP client · key-source pin · dead_health reader\nLocal jitter failover -> OS CSPRNG (signalled)",
        fc="#ffffff", ec="#2b5c8f", lw=1.3, title_size=8.3, sub_size=6.3, title_y=0.72, sub_y=0.30)

    box(ax, ctrl_x, 4.46, ctrl_w, 1.32,
        "DriftingLanePartition & VIPPool",
        "Sliding window W = 120 · keyed HMAC-SHA256 stream\nQuarantine Q = 41 s (I = 30 s) · local in_use_map / reuse filter",
        fc="#eff6ff", ec="#1d4ed8", lw=1.3, title_size=8.1, sub_size=5.85, title_y=0.72, sub_y=0.30)

    box(ax, ctrl_x, 2.50, ctrl_w, 1.32,
        "MutationScheduler & LaneLease",
        "Per-host firing (I + U[0, ρ]) · on_restore (clock / hook / fork)\nCached safe_until -> fail-closed withdrawal (2.5 s look-ahead)",
        fc="#ecfdf5", ec="#047857", lw=1.3, title_size=8.1, sub_size=5.8, title_y=0.72, sub_y=0.30)

    box(ax, ctrl_x, 0.54, ctrl_w, 1.32,
        "DeadHealth Tracker & /health",
        "healthy (200) | degraded (503) | withdrawn (503)\nCRITICAL logs · coordination fingerprint & secret_id",
        fc="#fef2f2", ec="#b91c1c", lw=1.3, title_size=8.1, sub_size=6.2, title_y=0.72, sub_y=0.30)

    # Arrows inside DEAD
    arrow(ax, 1.82, 1.48, 1.82, 1.92, color="#475569", ls="--", label="reseed", lx=1.25, ly=1.70, lsize=6.2)
    arrow(ax, 1.82, 3.32, 1.82, 4.04, color="#c27803", label="mix (Eq. 3)", lx=1.18, ly=3.68, lsize=6.3)
    # seed & u cleanly through gap at x=3.28
    poly_arrow(ax, [(3.28, 1.48), (3.28, 3.72), (2.75, 3.72), (2.75, 4.04)],
               color="#475569", ls="--", label="seed & u", lx=3.28, ly=3.48, lsize=6.1)
    # Reseeder -> DEAD /health
    arrow(ax, 3.16, 2.62, 3.59, 2.62, color="#b91c1c")

    # Subsystems up to HTTP Server
    arrow(ax, 1.82, 5.81, 1.82, 6.66, color="#c27803", label="entropy", lx=1.82, ly=6.24, lsize=6.4)
    arrow(ax, 4.78, 5.81, 4.78, 6.66, color="#6d28d9", label="epoch keys", lx=4.78, ly=6.24, lsize=6.4)
    arrow(ax, 7.78, 5.81, 7.78, 6.66, color="#047857", label="leases", lx=7.78, ly=6.24, lsize=6.4)
    # DEAD /health -> HTTP Server through gap x=6.28
    poly_arrow(ax, [(6.28, 3.32), (6.28, 6.66)], color="#b91c1c", ls=":",
               label="health", lx=6.28, ly=6.16, lsize=6.1)

    # DEAD <-> Controller HTTP channel
    arrow(ax, 9.16, 7.36, 10.89, 7.36, color="#1d4ed8", lw=1.45, style="<|-|>", ms=9,
          label="HTTP\n(mTLS cross-host)", lx=10.02, ly=7.76, lsize=6.2, lcolor="#1e3a5f")
    arrow(ax, 9.16, 6.96, 10.89, 6.96, color="#047857", lw=1.25, style="<|-|>", ms=8,
          label="keys · draws\nleases · health", lx=10.02, ly=6.48, lsize=6.1, lcolor="#065f46")

    # Arrows inside Controller
    arrow(ax, 13.45, 6.36, 13.45, 5.84, color="#1d4ed8", label="keys & draws", lx=12.45, ly=6.10, lsize=6.2)
    arrow(ax, 13.45, 4.40, 13.45, 3.88, color="#334155", style="<|-|>", ms=8,
          label="safe_until / withdraw", lx=12.20, ly=4.14, lsize=6.2)
    arrow(ax, 13.45, 2.44, 13.45, 1.92, color="#b91c1c", label="failures & withdrawals", lx=12.22, ly=2.18, lsize=6.2)

    # Clean right-channel routing for leases/jitter and dead_health (zero box crossings!)
    poly_arrow(ax, [(16.06, 6.90), (16.48, 6.90), (16.48, 3.16), (16.06, 3.16)],
               color="#047857", label="leases /\njitter", lx=16.48, ly=5.12, lsize=6.0)
    poly_arrow(ax, [(16.06, 7.30), (17.04, 7.30), (17.04, 1.20), (16.06, 1.20)],
               color="#b91c1c", ls=":", label="dead_\nhealth", lx=17.04, ly=3.95, lsize=5.9)

    out_pdf = os.path.join(OUT_DIR, "DEAD_Architecture_v2.pdf")
    fig.savefig(out_pdf, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    print("Wrote", out_pdf)


def build_drifting_lanes():
    fig, ax = plt.subplots(figsize=(11.2, 5.6))
    ax.set_xlim(0, 16.0)
    ax.set_ylim(0, 8.2)
    ax.axis("off")

    lane_colors = {
        0: ("#dbeafe", "#1d4ed8", "L0"),
        1: ("#fef3c7", "#b45309", "L1"),
        2: ("#dcfce7", "#15803d", "L2"),
    }

    # --- Panel A: Sliding-window derivation (top) ---
    ax.text(0.25, 7.90, "(a) Sliding-window lane partition (illustrative $n = 9$, $K = 3$ lanes; position $p \\mapsto$ lane $p\\ \\mathrm{mod}\\ K$)",
            ha="left", va="center", fontsize=8.8, fontweight="bold", color="#0f172a")

    # Sorted layout strip on left
    ax.text(0.30, 7.30, "Sorted candidate pool ($0 \\dots n-1$)", ha="left", va="center", fontsize=7.6, fontweight="bold", color="#334155")
    cell_w, cell_h = 0.44, 0.56
    for i in range(9):
        lane = i % 3
        fc, ec, _ = lane_colors[lane]
        x = 0.30 + i * (cell_w + 0.04)
        rect = Rectangle((x, 6.45), cell_w, cell_h, facecolor=fc, edgecolor=ec, lw=1.1)
        ax.add_patch(rect)
        ax.text(x + cell_w / 2, 6.73, f"$a_{i}$", ha="center", va="center", fontsize=7.5, fontweight="bold", color="#0f172a")
        ax.text(x + cell_w / 2, 6.26, f"L{lane}", ha="center", va="center", fontsize=6.5, color=ec)

    # Sliding window of W keys (middle-top)
    win_x, win_y, win_w, win_h = 5.15, 5.98, 4.95, 1.50
    win_box = FancyBboxPatch((win_x, win_y), win_w, win_h,
                             boxstyle="round,pad=0.06,rounding_size=0.14",
                             facecolor="#f8fafc", edgecolor="#6d28d9", lw=1.3, zorder=2)
    ax.add_patch(win_box)
    ax.text(win_x + win_w / 2, 7.22, "Active window of $W$ epoch keys",
            ha="center", va="center", fontsize=7.8, fontweight="bold", color="#4c1d95")
    ax.text(win_x + win_w / 2, 6.76, r"$A_e = \tau_e \circ \tau_{e-1} \circ \dots \circ \tau_{e-W+1}$",
            ha="center", va="center", fontsize=8.6, color="#1e1b4b")
    ax.text(win_x + win_w / 2, 6.24, "HMAC-SHA256($k_j$, \"dead-v2-drift|\" $\\Vert$ ctr)\nMixing floor: $W \\cdot S \\geq n \\ln n$",
            ha="center", va="center", fontsize=6.5, color="#475569", linespacing=1.25)

    arrow(ax, 4.66, 6.73, 5.08, 6.73, color="#334155", lw=1.25)

    # Epoch e -> e+1 transition (right)
    arr_e = ["$a_7$", "$a_1$", "$a_5$", "$a_3^*$", "$a_4$", "$a_2$", "$a_6$", "$a_8$", "$a_0$"]
    arr_e1 = ["$a_7$", "$a_3^*$", "$a_5$", "$a_1$", "$a_4$", "$a_2$", "$a_6$", "$a_8$", "$a_0$"]
    rx0 = 10.75
    rcw = 0.50

    ax.text(rx0, 7.36, "Epoch $e$ arrangement $A_e$", ha="left", va="center", fontsize=7.6, fontweight="bold", color="#334155")
    for i, lbl in enumerate(arr_e):
        lane = i % 3
        fc, ec, _ = lane_colors[lane]
        x = rx0 + i * (rcw + 0.04)
        hl = (lbl == "$a_3^*$")
        rect = Rectangle((x, 6.66), rcw, 0.50,
                         facecolor="#fee2e2" if hl else fc,
                         edgecolor="#dc2626" if hl else ec,
                         lw=1.7 if hl else 1.0)
        ax.add_patch(rect)
        ax.text(x + rcw / 2, 6.91, lbl, ha="center", va="center",
                fontsize=7.3, fontweight="bold", color="#991b1b" if hl else "#0f172a")

    arrow(ax, 10.18, 6.91, 10.68, 6.91, color="#6d28d9", lw=1.25)

    # Step e -> e+1 arrow with side label
    arrow(ax, 12.10, 6.60, 12.10, 5.84, color="#dc2626", lw=1.45)
    ax.text(12.30, 6.22, "drop $\\tau_{e-W+1}$, prepend $\\tau_{e+1}$\n(mean $2S$, max $2\\lceil S \\rceil$ transpositions)",
            ha="left", va="center", fontsize=6.6, color="#991b1b", linespacing=1.25)

    ax.text(rx0, 5.64, "Epoch $e+1$ arrangement $A_{e+1}$ ($a_3^*$ moves L0 $\\to$ L1)",
            ha="left", va="center", fontsize=7.5, fontweight="bold", color="#991b1b")
    for i, lbl in enumerate(arr_e1):
        lane = i % 3
        fc, ec, _ = lane_colors[lane]
        x = rx0 + i * (rcw + 0.04)
        hl = (lbl == "$a_3^*$")
        rect = Rectangle((x, 4.94), rcw, 0.50,
                         facecolor="#fee2e2" if hl else fc,
                         edgecolor="#dc2626" if hl else ec,
                         lw=1.7 if hl else 1.0)
        ax.add_patch(rect)
        ax.text(x + rcw / 2, 5.19, lbl, ha="center", va="center",
                fontsize=7.3, fontweight="bold", color="#991b1b" if hl else "#0f172a")

    # Clean two-row legend under left & middle
    leg_items = [
        (0.30, 5.34, "#dbeafe", "#1d4ed8", "Lane 0 ($p\\ \\mathrm{mod}\\ 3 = 0$)"),
        (2.85, 5.34, "#fef3c7", "#b45309", "Lane 1 ($p\\ \\mathrm{mod}\\ 3 = 1$)"),
        (5.40, 5.34, "#dcfce7", "#15803d", "Lane 2 ($p\\ \\mathrm{mod}\\ 3 = 2$)"),
        (0.30, 4.92, "#fee2e2", "#dc2626", "Transferred address $a_3^*$ (quarantined upon entry to Lane 1)"),
    ]
    for lx, ly, fc, ec, text in leg_items:
        ax.add_patch(Rectangle((lx, ly), 0.30, 0.24, facecolor=fc, edgecolor=ec, lw=1.2))
        ax.text(lx + 0.40, ly + 0.12, text, ha="left", va="center", fontsize=6.9, color="#334155")

    # Divider line
    ax.plot([0.25, 15.75], [4.52, 4.52], color="#cbd5e1", lw=1.0, ls="--")

    # --- Panel B: Quarantine and fail-closed withdrawal timeline (bottom) ---
    ax.text(0.25, 4.20, "(b) Quarantine hold-off and fail-closed withdrawal when $a_3^*$ transfers from Lane 0 to Lane 1 at epoch boundary $t_b$",
            ha="left", va="center", fontsize=8.8, fontweight="bold", color="#0f172a")

    t0 = 2.25      # start of diagram
    tb = 3.85      # epoch boundary t_b
    t_mut = 8.95   # t_b + I + rho (37.5 s)
    t_wdr = t_mut  # safe_until - lookahead = t_b + Q - 2*skew - 2.5 s (37.5 s)
    t_la = 10.95   # safe_until = t_b + Q - 2*skew (40.0 s)
    t_q = 12.10    # t_b + Q (41.0 s)
    t_end = 15.55

    # Horizontal axis line
    ax.annotate("", xy=(t_end + 0.18, 0.88), xytext=(t0 - 0.15, 0.88),
                arrowprops=dict(arrowstyle="-|>", color="#334155", lw=1.2))
    ax.text(t_end + 0.15, 0.56, "time", ha="right", va="center", fontsize=7.4, color="#334155")

    # Vertical guide lines & non-overlapping labels
    guides = [
        (tb, "$t_b$\n(epoch boundary)", "#475569", "center", 0.0),
        (t_wdr, "$t_b + Q - 2 \\cdot$ skew $- 2.5$ s\n(withdraw deadline)", "#b91c1c", "right", -0.08),
        (t_la, "safe_until\n$t_b + Q - 2 \\cdot$ skew", "#b91c1c", "center", 0.0),
        (t_q, "$t_b + Q$\n(41 s default)", "#15803d", "left", 0.08),
    ]
    for tx, lbl, col, ha, dx in guides:
        ax.plot([tx, tx], [0.88, 3.82], color=col, lw=1.0, ls=":", zorder=1)
        ax.text(tx + dx, 0.48, lbl, ha=ha, va="center", fontsize=6.8, color=col)

    # Row 1: Old holder (Lane 0 / Replica 0)
    y_old = 2.92
    ax.text(0.25, y_old + 0.30, "Replica 0\n(old owner, L0)", ha="left", va="center", fontsize=7.5, fontweight="bold", color="#1d4ed8")
    ax.add_patch(Rectangle((t0, y_old), tb - t0, 0.60, facecolor="#dbeafe", edgecolor="#1d4ed8", lw=1.1))
    ax.text((t0 + tb) / 2, y_old + 0.30, "holds $a_3^*$", ha="center", va="center", fontsize=7.1, color="#1e3a8a")

    ax.add_patch(Rectangle((tb, y_old), t_mut - tb, 0.60, facecolor="#eff6ff", edgecolor="#1d4ed8", lw=1.1, ls="--"))
    ax.text((tb + t_mut) / 2, y_old + 0.30, "mutates off $a_3^*$ within $I + \\rho$  (30 + 7.5 s at defaults)",
            ha="center", va="center", fontsize=7.0, color="#1e40af")

    ax.add_patch(Rectangle((t_wdr, y_old), t_la - t_wdr, 0.60, facecolor="#fecaca", edgecolor="#b91c1c", lw=1.2))
    ax.text((t_wdr + t_la) / 2, y_old + 0.30, "2.5 s look-ahead\n(withdrawn)",
            ha="center", va="center", fontsize=6.2, fontweight="bold", color="#7f1d1d")

    ax.add_patch(Rectangle((t_la, y_old), t_q - t_la, 0.60, facecolor="#fee2e2", edgecolor="#b91c1c", lw=1.1))
    ax.text((t_la + t_q) / 2, y_old + 0.30, "$2 \\cdot$ skew\n(1.0 s)", ha="center", va="center", fontsize=6.2, color="#991b1b")
    ax.text((t_la + t_q) / 2, y_old + 0.75, "skew margin", ha="center", va="center", fontsize=5.8, color="#991b1b")

    ax.add_patch(Rectangle((t_q, y_old), t_end - t_q, 0.60, facecolor="#f1f5f9", edgecolor="#94a3b8", lw=0.9))
    ax.text((t_q + t_end) / 2, y_old + 0.30, "$a_3^*$ no longer held by L0", ha="center", va="center", fontsize=7.0, color="#475569")

    # Row 2: New owner (Lane 1 / Replica 1)
    y_new = 1.54
    ax.text(0.25, y_new + 0.30, "Replica 1\n(new owner, L1)", ha="left", va="center", fontsize=7.5, fontweight="bold", color="#b45309")
    ax.add_patch(Rectangle((t0, y_new), tb - t0, 0.60, facecolor="#f8fafc", edgecolor="#cbd5e1", lw=0.9))
    ax.text((t0 + tb) / 2, y_new + 0.30, "not in L1", ha="center", va="center", fontsize=6.9, color="#64748b")

    ax.add_patch(Rectangle((tb, y_new), t_q - tb, 0.60, facecolor="#fef3c7", edgecolor="#b45309", lw=1.3, hatch="///"))
    ax.text((tb + t_q) / 2, y_new + 0.30, "$a_3^*$ quarantined in L1  (unselectable until $t_b + Q$; $Q = G + 2 \\cdot$ skew $= 41$ s)",
            ha="center", va="center", fontsize=6.9, fontweight="bold", color="#78350f",
            bbox=dict(boxstyle="round,pad=0.16", fc="#fffbeb", ec="none", alpha=0.94))

    ax.add_patch(Rectangle((t_q, y_new), t_end - t_q, 0.60, facecolor="#dcfce7", edgecolor="#15803d", lw=1.2))
    ax.text((t_q + t_end) / 2, y_new + 0.30, "eligible in L1 (zero overlap)", ha="center", va="center", fontsize=7.0, fontweight="bold", color="#14532d")

    # Bracket showing zero overlap
    ax.annotate("", xy=(t_q, 2.46), xytext=(tb, 2.46),
                arrowprops=dict(arrowstyle="<->", color="#475569", lw=1.05))
    ax.text((tb + t_q) / 2, 2.55, "Quarantine window $Q = I + \\rho + 2.5$ s (poll gap) $+ 2 \\cdot$ skew  $\\Rightarrow$  strictly disjoint ownership",
            ha="center", va="bottom", fontsize=6.9, color="#334155")

    out_pdf = os.path.join(OUT_DIR, "fig_drifting_lanes.pdf")
    fig.savefig(out_pdf, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    print("Wrote", out_pdf)


if __name__ == "__main__":
    build_dead_v2_arch()
    build_drifting_lanes()
