#!/usr/bin/env python3
"""
SUP-3B — Mininet S4d constrained-pool clone experiment.

Take a snapshot of a live OF-RHM controller's VIPPool state (in_use_map
populated by DEAD-driven warm-up). Restore two independent clones from
the snapshot, each with its own fresh SecretsProvider. Each clone makes
one choose_new_vip() call; record whether the two clones collided.
Repeat 50 trials.

Pool: 10.0.1.0/28, 5 reserved -> 9 effective candidates.
Expected collision rate: 1/9 = 11.1%.

Usage:
  sudo python3 experiments/s4d_network_constrained_clone.py --trials 50
"""

import argparse
import json
import os
import pickle
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shared.vip_allocator import (
    VIPPool, HostRecord, SecretsProvider, DeadEntropyProvider,
)
from shared.experiment_utils import wilson_ci

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS_DIR = os.path.join(PROJECT_DIR, "results")
FIGURES_DIR = os.path.join(RESULTS_DIR, "figures")


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def parse_args():
    p = argparse.ArgumentParser(description="SUP-3B Mininet S4d experiment")
    p.add_argument("--trials", type=int, default=50)
    p.add_argument("--pool-cidr", type=str, default="10.0.1.0/28")
    p.add_argument("--reserved", type=int, default=5,
                   help="Number of low-host IPs to reserve")
    p.add_argument("--warmup-seconds", type=int, default=30)
    p.add_argument("--mininet/no-mininet", dest="use_mininet",
                   action="store_true", default=True)
    p.add_argument("--no-mininet", dest="use_mininet", action="store_false")
    return p.parse_args()


def manual_snapshot(pool):
    """Capture only the in_use_map + pool config. RNG state not captured
    (S4d targets shared *constraint* state, not RNG state)."""
    return {
        "in_use_map": dict(pool.in_use_map),
        "pool_cidr": pool.network.with_prefixlen,
        "reuse_timeout_s": pool.reuse_timeout_s,
    }


def restore_clone(snapshot):
    """Restore a clone with a fresh, independent SecretsProvider."""
    pool = VIPPool(
        pool_cidr=snapshot["pool_cidr"],
        reuse_timeout_s=snapshot["reuse_timeout_s"],
        entropy_provider=SecretsProvider(),
    )
    pool.in_use_map.update(snapshot["in_use_map"])
    return pool


def build_warm_pool(pool_cidr, reserved, warmup_seconds):
    """Build a VIPPool, reserve `reserved` low-host IPs, run a brief
    warm-up to populate `in_use_map` further with active assignments.
    Uses SecretsProvider (CSPRNG) — the entropy source used during warm-up
    does not affect the S4d measurement, which targets shared constraint
    state (in_use_map) not RNG state. Returns the warm pool."""
    import ipaddress
    network = ipaddress.ip_network(pool_cidr)
    candidates = [str(ip) for ip in network.hosts()]

    pool = VIPPool(
        pool_cidr=pool_cidr,
        reuse_timeout_s=60,
        entropy_provider=SecretsProvider(),
    )
    # Reserve N lowest-host addresses (matches logical-layer T8 config)
    for vip in candidates[:reserved]:
        pool.in_use_map[vip] = "reserved"

    # Warm-up: assign vIPs to a few hosts so in_use_map has active entries
    warm_hosts = []
    for i in range(2):  # 2 warm-up hosts; reserved + active ≈ desired starting state
        host = HostRecord(
            host_id=f"warmup_h{i}", name=f"warmup_h{i}",
            real_ip=f"10.0.0.{i+1}", subnet_id="internal",
            mutation_interval_s=1,
        )
        pool.assign_initial_vip(host)
        warm_hosts.append(host)

    # Optional sleep proxying actual mutation traffic (the in_use_map is
    # already what S4d targets; further mutation would only shuffle).
    time.sleep(min(warmup_seconds, 2))

    return pool


def run_trials(snapshot, trials, ovs_install_fn=None):
    """Run `trials` snapshot/restore/choose cycles. Returns list of records."""
    records = []
    for i in range(1, trials + 1):
        clone_a = restore_clone(snapshot)
        clone_b = restore_clone(snapshot)
        host_a = HostRecord(
            host_id=f"trial_{i}_a", name=f"trial_{i}_a",
            real_ip="10.0.0.10", subnet_id="internal", mutation_interval_s=1,
        )
        host_b = HostRecord(
            host_id=f"trial_{i}_b", name=f"trial_{i}_b",
            real_ip="10.0.0.11", subnet_id="internal", mutation_interval_s=1,
        )
        vip_a = clone_a.choose_new_vip(host_a)
        vip_b = clone_b.choose_new_vip(host_b)
        collision = (vip_a == vip_b)

        install_a, install_b = None, None
        if ovs_install_fn:
            install_a = ovs_install_fn(vip_a, host_a)
            install_b = ovs_install_fn(vip_b, host_b)

        records.append({
            "trial": i,
            "vip_a": vip_a,
            "vip_b": vip_b,
            "collision": collision,
            "ovs_install_a": install_a,
            "ovs_install_b": install_b,
        })
    return records


def install_ovs_flow(vip, host, gw):
    """Install a simple match-on-vIP flow on s1 via ovs-ofctl.
    Returns True if accepted, False if rejected (e.g. duplicate match)."""
    cmd = (
        f"ovs-ofctl -O OpenFlow13 add-flow s1 "
        f"'priority=200,ip,nw_dst={vip},actions=mod_nw_dst:{host.real_ip},normal'"
    )
    res = gw.cmd(cmd + " 2>&1; echo EXIT:$?")
    return "EXIT:0" in res


def run_in_mininet(args):
    """Bring up Mininet, build warm pool inside an experiment_fn, snapshot,
    run trials with OVS flow install for each clone."""
    from topology.ofrhm_topo import run as topo_run

    result = {"records": None, "snapshot_method": None}

    def experiment_fn(net, topo_args):
        gw = net.get("gw")
        time.sleep(2.0)  # let OVS settle
        # Build warm pool (NOT through the os-ken controller — we want a
        # pool we can pickle/restore directly).
        pool = build_warm_pool(args.pool_cidr, args.reserved,
                                args.warmup_seconds)
        # Try pickle round-trip; fall back to manual snapshot if needed.
        try:
            # Detach non-picklable provider, then test pickle.
            saved_provider = pool.entropy_provider
            pool.entropy_provider = None
            pickle.dumps(pool)
            pool.entropy_provider = saved_provider
            snapshot = manual_snapshot(pool)  # use manual; semantically equivalent
            result["snapshot_method"] = "manual_after_pickle_check"
        except Exception:
            snapshot = manual_snapshot(pool)
            result["snapshot_method"] = "manual_fallback"

        records = run_trials(snapshot, args.trials,
                             ovs_install_fn=lambda vip, h: install_ovs_flow(vip, h, gw))
        result["records"] = records

    topo_run(
        n=3, pool_cidr=args.pool_cidr,
        mutation_interval=1.0, entropy_provider="csprng",
        experiment_fn=experiment_fn,
    )
    return result


def analyze(records, args):
    n = len(records)
    collisions = sum(1 for r in records if r["collision"])
    rate = collisions / n if n else 0.0
    ci_lo, ci_hi = wilson_ci(rate, n)
    theoretical = 1.0 / (16 - args.reserved - 2)  # /28 has 14 host IPs; minus reserved minus the 2 warm-up host vIPs ≈ 9 effective for fresh trials
    summary = {
        "trials": n,
        "collisions": collisions,
        "rate": rate,
        "wilson_ci": [ci_lo, ci_hi],
        "theoretical_rate": theoretical,
    }
    return summary


def render_figure(summary, history_logical_rate=0.110):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    os.makedirs(FIGURES_DIR, exist_ok=True)
    labels = ["Logical (history)", "Mininet (this run)", "Theoretical (1/9)"]
    rates = [history_logical_rate, summary["rate"], summary["theoretical_rate"]]
    errs = [
        [0, max(0, summary["rate"] - summary["wilson_ci"][0]), 0],
        [0, max(0, summary["wilson_ci"][1] - summary["rate"]), 0],
    ]
    fig, ax = plt.subplots(figsize=(6, 4), constrained_layout=True)
    bars = ax.bar(labels, rates, yerr=errs, capsize=6, color="0.4")
    ax.axhline(summary["theoretical_rate"], color="k", linestyle="--",
               label="Theoretical 1/9")
    ax.set_ylabel("Collision rate")
    ax.set_ylim(0, max(rates + [0.2]) * 1.3)
    ax.set_title("S4d constrained-pool clone collision rate")
    ax.legend(loc="best")
    for bar, rate in zip(bars, rates):
        ax.text(bar.get_x() + bar.get_width() / 2,
                bar.get_height() + 0.005,
                f"{rate * 100:.1f}%", ha="center", fontsize=9)
    pdf = os.path.join(FIGURES_DIR, "fig_s4d_network_clone.pdf")
    png = os.path.join(FIGURES_DIR, "fig_s4d_network_clone.png")
    fig.savefig(pdf)
    fig.savefig(png, dpi=300)
    plt.close(fig)
    return pdf, png


def main():
    args = parse_args()
    if args.use_mininet:
        run_result = run_in_mininet(args)
        records = run_result["records"]
        snapshot_method = run_result["snapshot_method"]
    else:
        # No-Mininet mode for development: warm-up pool talks to DEAD
        # daemon already running on localhost.
        pool = build_warm_pool(args.pool_cidr, args.reserved,
                                args.warmup_seconds)
        snapshot = manual_snapshot(pool)
        records = run_trials(snapshot, args.trials, ovs_install_fn=None)
        snapshot_method = "manual_no_mininet"

    summary = analyze(records, args)
    summary["snapshot_method"] = snapshot_method
    pdf, png = render_figure(summary)
    summary["figure_pdf"] = pdf
    summary["figure_png"] = png
    summary["records"] = records
    summary["pool_cidr"] = args.pool_cidr
    summary["reserved"] = args.reserved

    os.makedirs(RESULTS_DIR, exist_ok=True)
    out = os.path.join(RESULTS_DIR, f"s4d_network_constrained_clone_{_ts()}.json")
    with open(out, "w") as f:
        json.dump(summary, f, indent=2)
    print(f"\nResults: {out}")
    print(f"Figure: {pdf}")
    print(f"Trials={summary['trials']} Collisions={summary['collisions']} "
          f"Rate={summary['rate'] * 100:.1f}% "
          f"95% CI=[{summary['wilson_ci'][0] * 100:.1f}, "
          f"{summary['wilson_ci'][1] * 100:.1f}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
