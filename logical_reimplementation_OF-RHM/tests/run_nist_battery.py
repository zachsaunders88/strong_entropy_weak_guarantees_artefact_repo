"""
SUP-1B — NIST SP 800-22 Rev 1a full-suite battery.

Runs all applicable NIST SP 800-22 Rev 1a tests against the 20 EMN and
20 os.urandom trial files in batter_eval_out/. Uses 1,000,000 bits
(125,000 bytes) per trial, meeting the minimum sequence length required
by NIST SP 800-22 Rev 1a for all applicable tests including Non-overlapping
Template Matching and Random Excursions Variant.

Reports per-test pass rates across 20 trials for both generators and
writes a 15-test x 20-trial green/red pass-fail heatmap figure.

Run from logical_reimplementation_OF-RHM/:
    python tests/run_nist_battery.py
"""

import os
import sys
import warnings
import numpy as np

try:
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    HAS_MPL = True
except ImportError:
    HAS_MPL = False
    print("[warn] matplotlib not available; heatmap will be skipped.")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nistrng import SP800_22R1A_BATTERY, check_eligibility_all_battery, run_all_battery, pack_sequence

OUTDIR          = "batter_eval_out"
# 1 Mbit = 1,000,000 bits = 125,000 bytes — NIST SP 800-22 Rev 1a minimum
BITS_PER_TRIAL  = 1_000_000
BYTES_PER_TRIAL = BITS_PER_TRIAL // 8      # 125,000 bytes
N_TRIALS        = 20
ALPHA           = 0.05

FIG_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "..", "paper_resources", "auxiliary_latex_files", "v16", "figures"
)
os.makedirs(FIG_DIR, exist_ok=True)


def load_seq(filepath: str):
    with open(filepath, "rb") as fh:
        raw = fh.read(BYTES_PER_TRIAL)
    if len(raw) < BYTES_PER_TRIAL:
        raise ValueError(
            f"{filepath}: expected {BYTES_PER_TRIAL} bytes, got {len(raw)}"
        )
    arr = np.frombuffer(raw, dtype=np.uint8)
    return pack_sequence(arr)          # uint8 bytes → int8 bits


def run_battery_on_file(filepath: str) -> dict:
    """Returns dict: display_name → passed (bool)."""
    seq      = load_seq(filepath)
    eligible = check_eligibility_all_battery(seq, SP800_22R1A_BATTERY)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        results = run_all_battery(seq, eligible, SP800_22R1A_BATTERY)
    return {r.name: r.passed for r, _ in results}


def run_variant(prefix: str) -> tuple:
    """Returns (per_test_dict, errors, trial_matrix).

    per_test_dict : test_name → [bool, ...]  (one bool per trial)
    trial_matrix  : list of dicts (one dict per successful trial)
    """
    per_test     = {}
    trial_matrix = []
    errors       = 0
    for i in range(N_TRIALS):
        path = os.path.join(OUTDIR, f"{prefix}_trial{i}.bin")
        if not os.path.exists(path):
            errors += 1
            trial_matrix.append({})
            continue
        try:
            outcomes = run_battery_on_file(path)
            for name, passed in outcomes.items():
                per_test.setdefault(name, []).append(bool(passed))
            trial_matrix.append(outcomes)
        except Exception as exc:
            errors += 1
            trial_matrix.append({})
            print(f"  ERROR trial {i}: {exc}")
    return per_test, errors, trial_matrix


def make_heatmap(sys_matrix: list, emn_matrix: list,
                 test_names: list, outpath: str) -> None:
    """Write a two-panel (os.urandom | EMN) pass/fail heatmap."""
    n_tests  = len(test_names)
    n_trials = N_TRIALS

    def build_grid(matrix):
        grid = np.full((n_tests, n_trials), np.nan)
        for col, trial_dict in enumerate(matrix):
            for row, name in enumerate(test_names):
                if name in trial_dict:
                    grid[row, col] = 1.0 if trial_dict[name] else 0.0
        return grid

    grid_sys = build_grid(sys_matrix)
    grid_emn = build_grid(emn_matrix)

    # Custom colormap: red=fail, green=pass, light grey=N/A
    from matplotlib.colors import ListedColormap
    cmap = ListedColormap(['#d73027', '#1a9850'])  # red, green

    fig, axes = plt.subplots(1, 2, figsize=(11, 5.5),
                             gridspec_kw={'wspace': 0.35})
    titles = ['os.urandom (SystemRandom)', 'EMN (DEAD)']

    for ax, grid, title in zip(axes, [grid_sys, grid_emn], titles):
        im = ax.imshow(grid, aspect='auto', vmin=0, vmax=1,
                       cmap=cmap, interpolation='nearest')
        ax.set_xticks(range(n_trials))
        ax.set_xticklabels([str(i) for i in range(n_trials)], fontsize=7)
        ax.set_yticks(range(n_tests))
        ax.set_yticklabels(test_names, fontsize=7)
        ax.set_xlabel('Trial', fontsize=9)
        ax.set_title(title, fontsize=10, pad=6)

        # Annotate N/A cells (nan)
        for row in range(n_tests):
            for col in range(n_trials):
                if np.isnan(grid[row, col]):
                    ax.text(col, row, 'N/A', ha='center', va='center',
                            fontsize=5, color='gray')

    # Shared colour-bar (pass / fail)
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(vmin=0, vmax=1))
    sm.set_array([])
    cbar = fig.colorbar(sm, ax=axes, fraction=0.02, pad=0.02)
    cbar.set_ticks([0.25, 0.75])
    cbar.set_ticklabels(['Fail', 'Pass'], fontsize=8)

    fig.suptitle(
        f'NIST SP 800-22 Rev 1a — {n_tests} applicable tests '
        f'× {n_trials} trials  ({BITS_PER_TRIAL:,} bits per trial)',
        fontsize=10
    )
    plt.savefig(outpath, bbox_inches='tight', dpi=150)
    plt.savefig(outpath.replace('.pdf', '.png'), bbox_inches='tight', dpi=150)
    print(f"Heatmap saved: {outpath}")


def main():
    print(f"NIST SP 800-22 Rev 1a battery")
    print(f"Sample : {BITS_PER_TRIAL:,} bits ({BYTES_PER_TRIAL:,} bytes) per trial")
    print(f"Trials : {N_TRIALS}\n")

    print("[1/2] os.urandom ...")
    sys_results, sys_err, sys_matrix = run_variant("sys")
    print(f"  Done ({N_TRIALS - sys_err} / {N_TRIALS} trials ok)")

    print("[2/2] EMN ...")
    emn_results, emn_err, emn_matrix = run_variant("emn")
    print(f"  Done ({N_TRIALS - emn_err} / {N_TRIALS} trials ok)\n")

    all_names = sorted(
        set(list(sys_results.keys()) + list(emn_results.keys()))
    )

    # Print summary table
    W = 38
    print(f"{'=' * (W + 28)}")
    print(f"{'Test':<{W}} {'os.urandom':>12} {'EMN':>12}")
    print(f"{'-' * (W + 28)}")

    unreliable = []
    for name in all_names:
        sv = sys_results.get(name, [])
        ev = emn_results.get(name, [])
        if not sv and not ev:
            continue
        sp = sum(sv)
        ep = sum(ev)
        ss = f"{sp}/{len(sv)}" if sv else "N/A"
        es = f"{ep}/{len(ev)}" if ev else "N/A"
        if sv and ev and sp == 0 and ep == 0:
            marker = " *"
            unreliable.append(name)
        else:
            marker = ""
        print(f"{name:<{W}} {ss:>12} {es:>12}{marker}")

    print(f"{'=' * (W + 28)}")

    # Count distinct applicable tests (at least one trial ran for either variant)
    applicable = [n for n in all_names
                  if sys_results.get(n) or emn_results.get(n)]
    n_applicable = len(applicable)
    print(f"\nApplicable tests : {n_applicable}")
    print(f"Expected FP rate : {ALPHA} × {N_TRIALS} = "
          f"{ALPHA * N_TRIALS:.1f} per test")

    if unreliable:
        print(f"\n* Both generators score 0 — likely library / sequence-length limit:")
        for t in unreliable:
            print(f"  – {t}")

    # Heatmap
    if HAS_MPL and all_names:
        heatmap_path = os.path.join(FIG_DIR, 'fig_nist_heatmap.pdf')
        make_heatmap(sys_matrix, emn_matrix, all_names, heatmap_path)

    # §5.4 write-up parameters
    sys_pass_all = [n for n in applicable
                    if all(sys_results.get(n, [False]))]
    emn_pass_all = [n for n in applicable
                    if all(emn_results.get(n, [False]))]
    print(f"\n§5.4 parameters:")
    print(f"  Applicable tests            : {n_applicable}")
    print(f"  os.urandom — all-trial pass : {len(sys_pass_all)}/{n_applicable}")
    print(f"  EMN        — all-trial pass : {len(emn_pass_all)}/{n_applicable}")


if __name__ == "__main__":
    main()
