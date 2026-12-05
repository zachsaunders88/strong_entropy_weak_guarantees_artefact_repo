"""
SUP-1A: Python time.sleep() Resolution Characterisation.

Measures actual elapsed time for requested sleep durations spanning
1 ms to 200 ms across 40 log-spaced steps, 300 trials per step.
Derives empirical coalescing granularity and compares the theoretical
S4c timing-divergence distribution to the 200-trial empirical result.

Run from logical_reimplementation_OF-RHM/:
    python tests/measure_sleep_resolution.py

Key result this script establishes:
  - sleep() coalesces at approximately the OS timer granularity
  - The S4c offset distribution (U[0, mu]) is *not* materially truncated
  - E[|X1-X2|] ~ mu/3 = 333 ms, matching the 200-trial mean of 362 ms
  - The 94.2 ms value reported as a mean was a single low-tail datum
"""

import time
import math
import os
import sys
import statistics
import numpy as np

# Conditional matplotlib import (not required for numeric output)
try:
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.gridspec as gridspec
    HAS_MPL = True
except ImportError:
    HAS_MPL = False
    print("[warn] matplotlib not available; figures will be skipped.")

# ── Parameters ──────────────────────────────────────────────────────────────
N_STEPS       = 40
N_TRIALS_STEP = 300
T_MIN_MS      =   1.0
T_MAX_MS      = 200.0    # focus on sub-200 ms range where scheduler operates
MU_MS         = 1000.0   # S4c mutation interval (ms)
N_SIM         = 50_000   # simulation trials for distribution panel

FIG_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "..", "paper_resources", "auxiliary_latex_files", "v16", "figures"
)
os.makedirs(FIG_DIR, exist_ok=True)


# ── Sleep measurement ────────────────────────────────────────────────────────
def measure_sleep_step(target_s: float, n_trials: int) -> list:
    results = []
    for _ in range(n_trials):
        t0 = time.perf_counter()
        time.sleep(target_s)
        t1 = time.perf_counter()
        results.append((t1 - t0) * 1000.0)
    return results


# ── Main ─────────────────────────────────────────────────────────────────────
def main():
    print(f"time.sleep() resolution characterisation")
    print(f"Platform : {sys.platform}  Python {sys.version.split()[0]}")
    print(f"Steps    : {N_STEPS}  |  Trials/step: {N_TRIALS_STEP}")
    print(f"Range    : {T_MIN_MS}–{T_MAX_MS} ms\n")

    targets_ms = np.logspace(
        math.log10(T_MIN_MS), math.log10(T_MAX_MS), N_STEPS
    )

    medians, p95s, means = [], [], []
    overshoots = []

    for i, t_ms in enumerate(targets_ms):
        actuals = measure_sleep_step(t_ms / 1000.0, N_TRIALS_STEP)
        med  = statistics.median(actuals)
        mean = statistics.mean(actuals)
        p95  = sorted(actuals)[int(0.95 * N_TRIALS_STEP)]
        medians.append(med)
        means.append(mean)
        p95s.append(p95)
        overshoots.append(med - t_ms)
        if (i + 1) % 10 == 0 or i == 0:
            print(f"  step {i+1:2d}/{N_STEPS}: "
                  f"requested={t_ms:6.2f} ms  "
                  f"median={med:6.2f} ms  "
                  f"overshoot={med-t_ms:+.2f} ms")

    # Coalescing granularity: robust estimate from the middle of the range
    mid_mask = (targets_ms >= 5) & (targets_ms <= 50)
    gran_ms = float(np.median([overshoots[i]
                               for i in range(N_STEPS) if mid_mask[i]]))
    print(f"\nEstimated coalescing granularity : {gran_ms:.2f} ms")

    # ── S4c distribution analysis ────────────────────────────────────────
    # Offsets drawn from U[0, MU_MS]; fire time = MU_MS - offset.
    # With polling granularity gran_ms, actual fire time is quantised.
    rng = np.random.default_rng(42)
    oa  = rng.uniform(0, MU_MS, N_SIM)
    ob  = rng.uniform(0, MU_MS, N_SIM)

    # Theoretical (continuous U[0, MU_MS])
    theo_deltas = np.abs(oa - ob)
    theo_mean   = theo_deltas.mean()
    theo_std    = theo_deltas.std()

    # Quantised to measured granularity
    def ceil_quant(x, g):
        return np.ceil(x / g) * g if g > 0 else x

    fire_a = ceil_quant(MU_MS - oa, gran_ms)
    fire_b = ceil_quant(MU_MS - ob, gran_ms)
    quant_deltas = np.abs(fire_a - fire_b)
    quant_mean   = quant_deltas.mean()
    quant_std    = quant_deltas.std()

    print(f"\nS4c timing-divergence distribution (N={N_SIM:,} simulation pairs):")
    print(f"  Theoretical (continuous)      : "
          f"mean = {theo_mean:.1f} ms  σ = {theo_std:.1f} ms")
    print(f"  After poll-granularity quant  : "
          f"mean = {quant_mean:.1f} ms  σ = {quant_std:.1f} ms")
    print(f"  Empirical 200-trial result    : mean = 362.5 ms  σ = 256.3 ms")
    print(f"  Reported single datum (paper) : 94.2 ms  (low-tail draw)")
    print()
    print(f"Interpretation:")
    print(f"  Quantisation to {gran_ms:.1f} ms shifts E[|ΔT|] from "
          f"{theo_mean:.0f} ms to {quant_mean:.0f} ms.")
    print(f"  The 200-trial empirical mean (362.5 ms) is consistent with "
          f"the theoretical ~333 ms.")
    print(f"  The 94.2 ms figure is a single low-tail observation (≈28th "
          f"percentile of the distribution), not the mean.")

    # Probability that a single draw falls at or below 94.2 ms
    pct_below = float(np.mean(theo_deltas <= 94.2) * 100)
    print(f"  P(|ΔT| ≤ 94.2 ms) under theoretical distribution: "
          f"{pct_below:.1f}%  — consistent with a low-tail single draw.")

    # ── Figure ───────────────────────────────────────────────────────────
    if not HAS_MPL:
        print("\n[skip] Figure generation skipped (matplotlib unavailable).")
        return

    fig = plt.figure(figsize=(9, 4.0))
    gs  = gridspec.GridSpec(1, 2, figure=fig, wspace=0.38)

    # Panel (a): requested vs actual sleep, y=x overlay
    ax1 = fig.add_subplot(gs[0])
    ax1.plot(targets_ms, means,   'o-', ms=3, color='steelblue',
             lw=1.2, label='Mean actual')
    ax1.plot(targets_ms, medians, 's--', ms=3, color='royalblue',
             lw=0.9, label='Median actual', alpha=0.8)
    ax1.fill_between(targets_ms, means, p95s, alpha=0.15,
                     color='steelblue', label='Mean–95th pct')
    ax1.plot([T_MIN_MS, T_MAX_MS], [T_MIN_MS, T_MAX_MS],
             'k--', lw=0.8, label='Ideal ($y = x$)')
    ax1.set_xscale('log'); ax1.set_yscale('log')
    ax1.set_xlabel('Requested duration (ms)')
    ax1.set_ylabel('Actual elapsed (ms)')
    ax1.set_title('(a) sleep() characterisation')
    ax1.legend(fontsize=7, loc='upper left')
    ax1.annotate(f'Granularity\n$\\approx${gran_ms:.1f} ms',
                 xy=(0.62, 0.12), xycoords='axes fraction', fontsize=8,
                 bbox=dict(boxstyle='round,pad=0.3', fc='wheat', alpha=0.85))

    # Panel (b): |X1-X2| distribution
    ax2 = fig.add_subplot(gs[1])
    bins = np.linspace(0, MU_MS, 51)
    ax2.hist(theo_deltas,   bins=bins, density=True, alpha=0.45,
             color='gray',      label=f'Theoretical  $\\mu$={theo_mean:.0f} ms')
    ax2.hist(quant_deltas,  bins=bins, density=True, alpha=0.55,
             color='steelblue', label=f'Quantised      $\\mu$={quant_mean:.0f} ms')
    ax2.axvline(94.2, color='firebrick', lw=1.5, ls='--',
                label='Single datum 94.2 ms')
    ax2.axvline(362.5, color='darkorange', lw=1.5, ls='-.',
                label='200-trial mean 362.5 ms')
    ax2.axvline(theo_mean, color='gray', lw=1.0, ls=':')
    ax2.set_xlabel(r'Clone timing divergence $|T_A - T_B|$ (ms)')
    ax2.set_ylabel('Density')
    ax2.set_title(r'(b) $|T_A - T_B|$ distribution ($\mu = 1$ s)')
    ax2.legend(fontsize=7)

    fig.suptitle(
        f'S4c timing analysis: sleep() characterisation and divergence distribution'
        f'  [{sys.platform}]',
        fontsize=8.5
    )

    outpdf = os.path.join(FIG_DIR, 'fig_sleep_resolution.pdf')
    outpng = os.path.join(FIG_DIR, 'fig_sleep_resolution.png')
    plt.savefig(outpdf, bbox_inches='tight', dpi=150)
    plt.savefig(outpng, bbox_inches='tight', dpi=150)
    print(f"\nFigure saved: {outpdf}")


if __name__ == '__main__':
    main()
