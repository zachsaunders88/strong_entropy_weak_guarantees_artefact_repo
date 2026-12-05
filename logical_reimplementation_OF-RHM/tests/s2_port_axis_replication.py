"""
CLO-6: S2 Cross-Replica Collision Replication on the Port Mutation Axis

Replicates the SUP-2B S2 collision experiment on the *port* axis alongside the
published IP axis, testing the taxonomy's axis-independence claim: that S1-S5 are
defined by when and how randomness is consumed during a mutation event, not by
which MTD dimension is randomised.

Both axes execute the same VIPPool selection and coordination code; only the
candidate list differs (VIPPool.from_candidates vs VIPPool(pool_cidr)).  A
reviewer seeing two separate implementations could reasonably ask whether the
axis-independence result is an artefact of the second implementation, so there is
only one code path here.

Pool sizing is matched so the two axes are directly comparable:

                     IP axis (published)   Port axis (this work)
  Nominal pool       10.0.1.0/28           ports 49152-49165
  Nominal size       14 usable hosts       14 ports
  Reserved           5                     5
  Effective n        9                     9
  Birthday at k=5    74.4%                 74.4%

The port window sits at the base of the IANA dynamic/private range.  It is
constrained rather than the full ephemeral range for the reason the camera-ready
already argues for port mutation: TIME_WAIT exclusions, service reservations, and
kernel hardening narrow the *effective* range far below the nominal ~28k of
net.ipv4.ip_local_port_range.  At n = 28,232 the k=5 Birthday bound is 0.035%, so a
1,000-step run would yield roughly zero collisions: a true but uninformative result
that demonstrates nothing about governance.

Three conditions per axis per k:

  PRNG          -- StandardRandomProvider (random.choice), no coordination
  CSPRNG        -- SecretsProvider (os.urandom), no coordination
  DEAD v1.1     -- Epoch-key coordination (MockCoordinatedProvider), unique
                   replica slot assignment

Outputs:
  - Console summary tables per axis, plus a per-k two-proportion z-test
  - figures/fig_s2_port_axis_scaling.pdf  (two panels, shared y-axis)
  - figures/fig_s2_port_axis_scaling.png
"""

import collections
import copy
import math
import os
import sys
from statistics import NormalDist

REPO_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.abspath(REPO_ROOT))
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from controller.vip_allocator import (
    VIPPool, HostRecord, StandardRandomProvider, SecretsProvider
)

# Reused rather than copied: these are genuinely axis-agnostic, and a second copy
# is a place for the two axes to silently diverge.
from s2_collision_scaling import (
    MockCoordinatedProvider, birthday_bound, wilson_ci, rule_of_three_upper
)

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

POOL_CIDR        = "10.0.1.0/28"   # 14 usable; 5 reserved -> n=9 effective
PORT_START       = 49152           # base of the IANA dynamic/private range
PORT_COUNT       = 14              # matched to the /28's usable host count
N_RESERVED       = 5
N_EFFECTIVE      = 9
K_VALUES         = [2, 3, 4, 5, 6, 7]

# 10,000 steps matches the camera-ready's S2 headline protocol (10 x 1,000 runs).
# The k=2..7 sweep itself mirrors SUP-2B, which used 1,000; the extra precision is
# needed for the equivalence test below, which at 1,000 steps has a 90% CI
# half-width of ~3.7pp near p=0.5 and so cannot support a +/-5pp margin.
NUM_STEPS        = 10_000

# Pre-specified TOST equivalence margin for the axis-independence claim. Chosen an
# order of magnitude below the governance effect the paper reports (74% -> 0%), so
# an equivalence verdict is meaningful rather than vacuous.
EQUIV_MARGIN     = 0.05

IP_SCOPE   = "clo6-ip-axis-scope"
PORT_SCOPE = "clo6-port-axis-scope"

FIGURES_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..",
    "logical_reimplementation_OF-RHM", "documentation", "results", "figures"
)


def port_candidates(start: int = PORT_START, count: int = PORT_COUNT):
    """Contiguous port window as strings, matching the IP axis's candidate type."""
    return [str(p) for p in range(start, start + count)]


PORT_CANDIDATES = port_candidates()


# ---------------------------------------------------------------------------
# Pool factories -- the only thing that differs between the two axes
# ---------------------------------------------------------------------------

def ip_pool_factory(**kwargs):
    return VIPPool(POOL_CIDR, **kwargs)


def port_pool_factory(**kwargs):
    return VIPPool.from_candidates(PORT_CANDIDATES, **kwargs)


def _reserve(pool):
    """
    Reserve the leading N_RESERVED slots positionally.

    The published IP-axis harnesses hardcode f"10.0.1.{i}" for i in 1..5, which is
    exactly the first five entries of a /28's available_vips.  Reserving by position
    reproduces that behaviour while remaining valid on any candidate list; a copied
    format string would reserve five addresses absent from the port pool, leaving
    n = 14 instead of 9 and reporting 55.3% instead of 74.4%.
    """
    for slot in pool.available_vips[:N_RESERVED]:
        pool.in_use_map[slot] = "reserved"


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def two_proportion_z(x1: int, n1: int, x2: int, n2: int):
    """
    Two-sided two-proportion z-test.  Returns (z, p_value).

    Used for the axis-independence test: a non-significant result at every k is
    the prediction the taxonomy makes.  Implemented with math.erfc so the script
    carries no scipy dependency.
    """
    if n1 == 0 or n2 == 0:
        return 0.0, 1.0
    p1, p2 = x1 / n1, x2 / n2
    p_pool = (x1 + x2) / (n1 + n2)
    se = math.sqrt(p_pool * (1 - p_pool) * (1 / n1 + 1 / n2))
    if se == 0:
        # Both proportions identical (e.g. 0/1000 vs 0/1000 under coordination).
        return 0.0, 1.0
    z = (p1 - p2) / se
    return z, math.erfc(abs(z) / math.sqrt(2))


def _summarise(collisions: int, steps: int) -> dict:
    rate = collisions / steps
    if collisions == 0:
        return {"collisions": collisions, "steps": steps, "rate": 0.0,
                "lo": 0.0, "hi": rule_of_three_upper(steps), "zero": True}
    lo, hi = wilson_ci(collisions, steps)
    return {"collisions": collisions, "steps": steps, "rate": rate,
            "lo": lo, "hi": hi, "zero": False}


# ---------------------------------------------------------------------------
# Core simulation
# ---------------------------------------------------------------------------

def _run_uncoordinated(pool_factory, k: int, entropy_factory, num_steps: int):
    """Run uncoordinated S2 (PRNG or CSPRNG).  Returns (collisions, steps)."""
    replicas = []
    for _ in range(k):
        pool = pool_factory(entropy_provider=entropy_factory())
        _reserve(pool)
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
            step_choices.append(pool.assign_initial_vip(host_def))

        counts = collections.Counter(step_choices)
        if any(c > 1 for c in counts.values()):
            collisions += 1

    return collisions, num_steps


def _run_coordinated(pool_factory, scope: str, k: int, num_steps: int):
    """
    Run DEAD v1.1 coordination.  Each replica gets a unique integer replica_id
    (0..k-1) and shares the same coordination scope, so all replicas perform the
    same deterministic shuffle and index distinct slots.

    replica_id must stay numeric: choose_new_vip falls back to hash(replica_id)
    if int() raises, and that path is PYTHONHASHSEED-dependent and reintroduces
    the very Birthday collisions being measured.
    """
    # _epoch_keys is class-level state shared across all instances.
    MockCoordinatedProvider.reset_epoch(scope)

    replicas = []
    for i in range(k):
        pool = pool_factory(
            entropy_provider=MockCoordinatedProvider(),
            replica_id=str(i),
            coordination_scope=scope,
        )
        _reserve(pool)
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
            step_choices.append(pool.choose_new_vip(h_clone))

        counts = collections.Counter(step_choices)
        if any(c > 1 for c in counts.values()):
            collisions += 1

    return collisions, num_steps


def run_axis(name: str, pool_factory, scope: str, num_steps: int = NUM_STEPS) -> dict:
    """Run all three conditions across K_VALUES for one mutation axis."""
    print(f"\n{'=' * 68}")
    print(f"Axis: {name}")
    print(f"{'=' * 68}")

    results = {}
    for k in K_VALUES:
        theory = birthday_bound(k, N_EFFECTIVE)
        results[k] = {}
        print(f"\n--- k = {k} replicas ---")
        print(f"  Theoretical Birthday bound: {theory * 100:.1f}%")

        for label, factory in (("PRNG", StandardRandomProvider),
                               ("CSPRNG", SecretsProvider)):
            coll, steps = _run_uncoordinated(pool_factory, k, factory, num_steps)
            r = _summarise(coll, steps)
            results[k][label] = r
            print(f"  {label:<7}: {r['rate'] * 100:.1f}%  "
                  f"(95% Wilson CI [{r['lo'] * 100:.1f}%, {r['hi'] * 100:.1f}%])")

        coll, steps = _run_coordinated(pool_factory, scope, k, num_steps)
        r = _summarise(coll, steps)
        results[k]["DEAD v1.1"] = r
        if r["zero"]:
            print(f"  DEAD v1.1: 0.0%  "
                  f"(95% upper bound < {r['hi'] * 100:.2f}% by rule of three)")
        else:
            print(f"  DEAD v1.1: {r['rate'] * 100:.1f}%  "
                  f"(95% Wilson CI [{r['lo'] * 100:.1f}%, {r['hi'] * 100:.1f}%])")

    return results


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def _print_summary_table(name: str, results: dict, theoretical: dict):
    print(f"\nSummary table -- {name}")
    print(f"{'k':>4}  {'Theory':>8}  {'PRNG':>8}  {'CSPRNG':>8}  {'DEAD v1.1':>10}")
    print("-" * 50)
    for k in K_VALUES:
        print(f"{k:>4}  {theoretical[k] * 100:>7.1f}%  "
              f"{results[k]['PRNG']['rate'] * 100:>7.1f}%  "
              f"{results[k]['CSPRNG']['rate'] * 100:>7.1f}%  "
              f"{results[k]['DEAD v1.1']['rate'] * 100:>9.1f}%")


def tost_equivalence(x1: int, n1: int, x2: int, n2: int, margin: float):
    """
    Two one-sided tests for equivalence of two proportions.

    Returns (diff, ci_lo, ci_hi, equivalent).  Equivalence at the given margin is
    concluded when the 90% CI for the difference lies entirely inside
    (-margin, +margin); the 90% level is the TOST convention for alpha = 0.05.

    A non-significant difference test is only a failure to reject, not evidence of
    sameness.  The axis-independence claim is an equivalence claim, so it needs a
    test that can supply positive evidence for it.
    """
    p1, p2 = x1 / n1, x2 / n2
    diff = p2 - p1
    se = math.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2)
    z90 = NormalDist().inv_cdf(0.95)
    lo, hi = diff - z90 * se, diff + z90 * se
    return diff, lo, hi, (lo > -margin and hi < margin)


def _holm(p_values, alpha=0.05):
    """Holm-Bonferroni step-down: returns a list of booleans, True = reject null."""
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    reject = [False] * m
    for rank, i in enumerate(order):
        if p_values[i] < alpha / (m - rank):
            reject[i] = True
        else:
            break   # step-down: once one fails, all larger p-values retain
    return reject


def _print_axis_independence(ip_results: dict, port_results: dict,
                             margin: float = EQUIV_MARGIN):
    print("\n" + "=" * 78)
    print("Axis-independence: port vs IP")
    print("=" * 78)
    print(f"Difference tests are Holm-corrected across the family of comparisons "
          f"(an\nuncorrected 5% test over 12 informative comparisons yields a false "
          f"positive in\nroughly 45% of runs).  Equivalence is assessed by TOST "
          f"against a pre-specified\nmargin of +/-{margin * 100:.0f} percentage "
          f"points.")
    print("-" * 78)

    rows = []
    for k in K_VALUES:
        for label in ("PRNG", "CSPRNG", "DEAD v1.1"):
            a, b = ip_results[k][label], port_results[k][label]
            z, p = two_proportion_z(a["collisions"], a["steps"],
                                    b["collisions"], b["steps"])
            diff, lo, hi, equiv = tost_equivalence(
                a["collisions"], a["steps"], b["collisions"], b["steps"], margin)
            rows.append({"k": k, "label": label, "ip": a["rate"], "port": b["rate"],
                         "z": z, "p": p, "diff": diff, "lo": lo, "hi": hi,
                         "equiv": equiv})

    reject = _holm([r["p"] for r in rows])

    print(f"{'k':>3}  {'condition':<10}  {'IP':>7}  {'port':>7}  {'diff':>8}  "
          f"{'p':>6}  {'Holm':>6}  {'90% CI for diff':>18}  {'equiv':<6}")
    print("-" * 78)
    for r, rej in zip(rows, reject):
        print(f"{r['k']:>3}  {r['label']:<10}  {r['ip'] * 100:>6.1f}%  "
              f"{r['port'] * 100:>6.1f}%  {r['diff'] * 100:>+7.1f}pp  "
              f"{r['p']:>6.3f}  {'REJECT' if rej else '  ns':>6}  "
              f"[{r['lo'] * 100:>+5.1f},{r['hi'] * 100:>+5.1f}]pp  "
              f"{'yes' if r['equiv'] else 'NO':<6}")

    print("-" * 78)
    no_difference = not any(reject)
    all_equivalent = all(r["equiv"] for r in rows)

    print(f"  {'PASS' if no_difference else 'FAIL'}  no Holm-significant "
          f"port-vs-IP difference in any condition")
    print(f"  {'PASS' if all_equivalent else 'FAIL'}  equivalence established at "
          f"+/-{margin * 100:.0f}pp for all {len(rows)} comparisons")
    if not all_equivalent:
        for r in rows:
            if not r["equiv"]:
                print(f"        k={r['k']} {r['label']}: 90% CI "
                      f"[{r['lo'] * 100:+.1f}, {r['hi'] * 100:+.1f}]pp exceeds margin")
    return no_difference and all_equivalent


def _check_acceptance(ip_results: dict, port_results: dict, theoretical: dict) -> bool:
    """Acceptance criteria from the CLO-6 implementation instructions, section 6."""
    print("\n" + "=" * 68)
    print("Acceptance criteria")
    print("=" * 68)
    ok = True

    # 1. PRNG/CSPRNG intervals must contain the theoretical Birthday bound.
    #
    # This is a family of 2 axes x 6 k x 2 conditions = 24 simultaneous checks.
    # Gating on uncorrected 95% intervals would reject a correct implementation
    # about 70% of the time (1 - 0.95^24), since ~1.2 exclusions per run are
    # expected by chance.  The gate therefore uses a Bonferroni-corrected
    # interval for a family-wise 5% error rate, while the 95% Wilson intervals
    # reported above (and in the paper) remain the conventional per-estimate ones.
    checks = [(name, k, label, results[k][label])
              for name, results in (("IP", ip_results), ("port", port_results))
              for k in K_VALUES
              for label in ("PRNG", "CSPRNG")]
    z_fw = NormalDist().inv_cdf(1 - (0.05 / len(checks)) / 2)

    ci_ok = True
    excluded_95 = 0
    for name, k, label, r in checks:
        if not (r["lo"] <= theoretical[k] <= r["hi"]):
            excluded_95 += 1
        lo_fw, hi_fw = wilson_ci(r["collisions"], r["steps"], z=z_fw)
        if not (lo_fw <= theoretical[k] <= hi_fw):
            ci_ok = False
            print(f"  FAIL  {name} axis k={k} {label}: family-wise CI "
                  f"[{lo_fw * 100:.1f}%, {hi_fw * 100:.1f}%] excludes "
                  f"bound {theoretical[k] * 100:.1f}%")
    ok &= ci_ok
    print(f"  {'PASS' if ci_ok else 'FAIL'}  PRNG/CSPRNG intervals bracket the "
          f"Birthday bound at every k, both axes")
    print(f"        (Bonferroni-corrected gate over {len(checks)} checks, "
          f"z={z_fw:.3f}; {excluded_95}/{len(checks)} uncorrected 95% intervals "
          f"exclude the bound, ~{0.05 * len(checks):.1f} expected by chance)")

    # 2. DEAD v1.1 must record zero collisions everywhere.
    dead_ok = True
    for results in (ip_results, port_results):
        for k in K_VALUES:
            dead_ok &= results[k]["DEAD v1.1"]["collisions"] == 0
    ok &= dead_ok
    ub = rule_of_three_upper(NUM_STEPS) * 100
    print(f"  {'PASS' if dead_ok else 'FAIL'}  DEAD v1.1 zero collisions at every k, "
          f"both axes (95% upper bound < {ub:.2f}%)")

    # 3. Port-axis headline at k=5 must land in the plausible band.
    headline_ok = True
    for label in ("PRNG", "CSPRNG"):
        rate = port_results[5][label]["rate"] * 100
        in_band = 71.0 <= rate <= 78.0
        headline_ok &= in_band
        if not in_band:
            print(f"  FAIL  port axis k=5 {label} = {rate:.1f}%, outside 71-78%. "
                  f"Check the reserved-slot construction first.")
    ok &= headline_ok
    print(f"  {'PASS' if headline_ok else 'FAIL'}  port axis k=5 within 71-78% "
          f"(theory {theoretical[5] * 100:.1f}%)")

    return ok


# ---------------------------------------------------------------------------
# Figure
# ---------------------------------------------------------------------------

def _plot_panel(ax, results, theoretical, title, show_legend):
    k_arr = np.array(K_VALUES)
    theory_arr = np.array([theoretical[k] * 100 for k in K_VALUES])

    ax.plot(k_arr, theory_arr, color="black", linestyle="--", linewidth=1.5,
            label="Theoretical Birthday bound", zorder=4)

    for label, colour, marker in (("PRNG", "#e15759", "o"),
                                  ("CSPRNG", "#4e79a7", "s")):
        rates = np.array([results[k][label]["rate"] * 100 for k in K_VALUES])
        lo = np.array([results[k][label]["lo"] * 100 for k in K_VALUES])
        hi = np.array([results[k][label]["hi"] * 100 for k in K_VALUES])
        ax.plot(k_arr, rates, color=colour, marker=marker, markersize=5,
                linewidth=1.4, label=f"{label} (observed)", zorder=3)
        ax.fill_between(k_arr, lo, hi, color=colour, alpha=0.18, zorder=2)

    dead_rates = np.array([results[k]["DEAD v1.1"]["rate"] * 100 for k in K_VALUES])
    dead_hi = np.array([results[k]["DEAD v1.1"]["hi"] * 100 for k in K_VALUES])
    ax.plot(k_arr, dead_rates, color="#59a14f", marker="^", markersize=5,
            linewidth=1.4, label="DEAD v1.1 (epoch-key)", zorder=5)
    ax.errorbar(k_arr, dead_rates, yerr=[np.zeros(len(K_VALUES)), dead_hi],
                fmt="none", color="#59a14f", capsize=4, linewidth=1.0, zorder=5)

    ax.set_title(title, fontsize=10)
    ax.set_xlabel("Number of replicas $k$", fontsize=11)
    ax.set_xticks(K_VALUES)
    ax.set_ylim(-3, 105)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    if show_legend:
        ax.legend(fontsize=8, loc="upper left", framealpha=0.9)
    ax.grid(axis="y", linestyle=":", linewidth=0.6, alpha=0.7)
    ax.spines[["top", "right"]].set_visible(False)


def _generate_figure(ip_results, port_results, theoretical):
    fig, (ax_ip, ax_port) = plt.subplots(1, 2, figsize=(9.5, 3.8), sharey=True)

    _plot_panel(ax_ip, ip_results, theoretical,
                f"IP axis ({POOL_CIDR})", show_legend=True)
    _plot_panel(ax_port, port_results, theoretical,
                f"Port axis ({PORT_START}–{PORT_START + PORT_COUNT - 1})",
                show_legend=False)

    ax_ip.set_ylabel("Collision rate (%)", fontsize=11)
    fig.tight_layout(pad=0.4)

    os.makedirs(FIGURES_DIR, exist_ok=True)
    pdf_path = os.path.join(FIGURES_DIR, "fig_s2_port_axis_scaling.pdf")
    png_path = os.path.join(FIGURES_DIR, "fig_s2_port_axis_scaling.png")
    fig.savefig(pdf_path, format="pdf", bbox_inches="tight")
    fig.savefig(png_path, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    return pdf_path, png_path


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("=" * 68)
    print("CLO-6: S2 Port-Axis Replication (k = 2..7, n = 9)")
    print(f"IP pool   : {POOL_CIDR}  ({N_RESERVED} reserved)")
    print(f"Port pool : {PORT_START}-{PORT_START + PORT_COUNT - 1}  "
          f"({N_RESERVED} reserved)")
    print(f"Effective candidates n = {N_EFFECTIVE}  |  steps per condition: "
          f"{NUM_STEPS}")
    print("=" * 68)

    theoretical = {k: birthday_bound(k, N_EFFECTIVE) for k in K_VALUES}

    ip_results = run_axis(f"IP mutation ({POOL_CIDR})", ip_pool_factory, IP_SCOPE)
    port_results = run_axis(
        f"Port mutation ({PORT_START}-{PORT_START + PORT_COUNT - 1})",
        port_pool_factory, PORT_SCOPE)

    print("\n" + "=" * 68)
    _print_summary_table("IP axis", ip_results, theoretical)
    _print_summary_table("Port axis", port_results, theoretical)

    independent = _print_axis_independence(ip_results, port_results)
    accepted = _check_acceptance(ip_results, port_results, theoretical)

    pdf_path, _ = _generate_figure(ip_results, port_results, theoretical)
    print(f"\nFigure saved to {os.path.normpath(pdf_path)} (and .png)")

    overall = independent and accepted
    print(f"\nOVERALL: {'PASS' if overall else 'FAIL'}")
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
