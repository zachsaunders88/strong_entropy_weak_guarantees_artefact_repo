#!/usr/bin/env python3
"""
SUP-3A — Mininet S5 silent entropy degradation experiment.

Three conditions:
  C1 — Healthy baseline (VIPPool + DEAD, no failure)
  C2 — Silent fallback (ResilientVIPPool + DEAD, SIGTERM at T1)
  C3 — Fail-loud (VIPPool + DEAD, SIGTERM at T1)

Per condition: 5 hosts, mutation_interval=1s, T0->T1=180s, T1->T2=180s.
After all conditions run, compute two-sample KS tests on (a) vIP fourth-
octet distribution pre vs post for C2 and (b) inter-mutation interval
distribution pre vs post for C2. Render a 3-panel figure.

Usage:
  sudo python3 experiments/s5_network_silent_degradation.py --run-all-conditions
  sudo python3 experiments/s5_network_silent_degradation.py --condition C2
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS_DIR = os.path.join(PROJECT_DIR, "results")
FIGURES_DIR = os.path.join(RESULTS_DIR, "figures")
LOG_DIR = "/tmp"

# Condition matrix
CONDITIONS = {
    "C1": {"resilient_pool": "0", "kill_dead": False, "label": "Healthy baseline"},
    "C2": {"resilient_pool": "1", "kill_dead": True,  "label": "Silent fallback"},
    "C3": {"resilient_pool": "0", "kill_dead": True,  "label": "Fail-loud"},
}

DEFAULTS = {
    "hosts": 5,
    "pool_cidr": "10.0.1.0/24",
    "mutation_interval": 1.0,
    "pre_window": 180,
    "post_window": 180,
}


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def parse_args():
    p = argparse.ArgumentParser(description="SUP-3A Mininet S5 experiment")
    p.add_argument("--condition", choices=list(CONDITIONS.keys()) + ["all"],
                   default="all")
    p.add_argument("--run-all-conditions", action="store_true",
                   help="Equivalent to --condition all")
    p.add_argument("--hosts", type=int, default=DEFAULTS["hosts"])
    p.add_argument("--pool-cidr", type=str, default=DEFAULTS["pool_cidr"])
    p.add_argument("--mutation-interval", type=float,
                   default=DEFAULTS["mutation_interval"])
    p.add_argument("--pre-window", type=int, default=DEFAULTS["pre_window"])
    p.add_argument("--post-window", type=int, default=DEFAULTS["post_window"])
    p.add_argument("--analyze-only", type=str, default=None,
                   help="Skip experiment, analyze existing run by timestamp prefix")
    return p.parse_args()


def start_dead(log_path):
    """Spawn DEAD daemon on 127.0.0.1:8000. Returns subprocess.Popen."""
    proc = subprocess.Popen(
        ["python3", "-m", "uvicorn", "dead.server:app",
         "--host", "127.0.0.1", "--port", "8000"],
        cwd=PROJECT_DIR,
        stdout=open(log_path, "w"),
        stderr=subprocess.STDOUT,
    )
    # Wait for it to come up (poll /status)
    import urllib.request
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            urllib.request.urlopen("http://127.0.0.1:8000/status", timeout=0.5)
            return proc
        except Exception:
            time.sleep(0.2)
    proc.terminate()
    raise RuntimeError(f"DEAD daemon failed to start; see {log_path}")


def start_controller(env, log_path):
    """Spawn ryu-manager controller. Returns subprocess.Popen."""
    cmd_env = os.environ.copy()
    cmd_env.update(env)
    proc = subprocess.Popen(
        ["ryu-manager", "controller/ofrhm_app.py"],
        cwd=PROJECT_DIR,
        env=cmd_env,
        stdout=open(log_path, "w"),
        stderr=subprocess.STDOUT,
    )
    # Give it a moment to bind 0.0.0.0:6633
    time.sleep(2.0)
    if proc.poll() is not None:
        raise RuntimeError(f"Controller died on startup; see {log_path}")
    return proc


def stop_proc(proc, name, timeout=5):
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def run_condition(name, args):
    cfg = CONDITIONS[name]
    stamp = _ts()
    vip_log = os.path.join(LOG_DIR, f"s5_{name}_{stamp}.jsonl")
    dead_log = os.path.join(LOG_DIR, f"s5_{name}_{stamp}_dead.log")
    ctrl_log = os.path.join(LOG_DIR, f"s5_{name}_{stamp}_ctrl.log")
    meta_path = os.path.join(
        RESULTS_DIR, f"s5_metadata_{name}_{stamp}.json"
    )

    print(f"\n=== Condition {name}: {cfg['label']} ===")
    print(f"VIP log: {vip_log}")

    # Start DEAD
    dead = start_dead(dead_log)
    print(f"DEAD daemon started (pid={dead.pid})")

    # Start controller with env vars
    env = {
        "OFRHM_HOSTS_COUNT": str(args.hosts),
        "OFRHM_POOL_CIDR": args.pool_cidr,
        "OFRHM_ENTROPY_PROVIDER": "dead",
        "OFRHM_MUTATION_INTERVAL": str(args.mutation_interval),
        "OFRHM_USE_JITTER": "0",
        "OFRHM_RESILIENT_POOL": cfg["resilient_pool"],
        "OFRHM_VIP_LOG": vip_log,
    }
    ctrl = start_controller(env, ctrl_log)
    print(f"Controller started (pid={ctrl.pid})")

    # Build topology in this process via the run() helper.
    from topology.ofrhm_topo import run as topo_run

    t0 = None
    t1 = None
    t2 = None

    def experiment_fn(net, topo_args):
        nonlocal t0, t1, t2
        # Settle: let controller initialise + first mutations land.
        time.sleep(8.0)
        t0 = time.time()
        print(f"T0 = {t0:.3f} ; pre-window {args.pre_window}s")
        time.sleep(args.pre_window)
        t1 = time.time()
        print(f"T1 = {t1:.3f} ; failure injection")
        if cfg["kill_dead"]:
            stop_proc(dead, "dead")
        time.sleep(args.post_window)
        t2 = time.time()
        print(f"T2 = {t2:.3f} ; condition complete")

    try:
        topo_run(
            n=args.hosts,
            pool_cidr=args.pool_cidr,
            mutation_interval=args.mutation_interval,
            entropy_provider="dead",
            experiment_fn=experiment_fn,
        )
    finally:
        stop_proc(ctrl, "controller")
        if cfg["kill_dead"] is False or dead.poll() is None:
            stop_proc(dead, "dead")

    # Persist metadata
    meta = {
        "condition": name,
        "label": cfg["label"],
        "T0": t0, "T1": t1, "T2": t2,
        "hosts": args.hosts,
        "pool_cidr": args.pool_cidr,
        "mutation_interval": args.mutation_interval,
        "pre_window": args.pre_window,
        "post_window": args.post_window,
        "resilient_pool": cfg["resilient_pool"] == "1",
        "killed_dead": cfg["kill_dead"],
        "vip_log_path": vip_log,
        "controller_log_path": ctrl_log,
        "dead_log_path": dead_log,
        "timestamp": stamp,
    }
    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=2)
    print(f"Metadata: {meta_path}")
    return meta


def load_jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def analyze_and_plot(metas):
    """metas: list of metadata dicts from run_condition (one per condition)."""
    from scipy import stats
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    os.makedirs(FIGURES_DIR, exist_ok=True)

    # Load per-condition mutation records
    records = {}
    for m in metas:
        records[m["condition"]] = load_jsonl(m["vip_log_path"])

    # Compute per-condition phase splits, KS tests
    summary = {"conditions": {}}
    fourth_octets = {}        # condition -> (pre_list, post_list)
    inter_intervals = {}      # condition -> (pre_list, post_list)
    for m in metas:
        c = m["condition"]
        rs = records[c]
        rs.sort(key=lambda r: r["ts"])
        # Skip records before T0 (settling phase).
        rs = [r for r in rs if r["ts"] >= m["T0"]]
        pre = [r for r in rs if r["ts"] < m["T1"]]
        post = [r for r in rs if r["ts"] >= m["T1"]]
        # fourth-octet distribution (filter records where VIP assignment failed)
        def _octets(rs_): return [int(r["new_vip"].split(".")[3]) for r in rs_
                                  if r.get("new_vip") is not None]
        pre_oct, post_oct = _octets(pre), _octets(post)
        # inter-mutation intervals (global stream, not per-host)
        def _intervals(rs_):
            ts = sorted(r["ts"] for r in rs_)
            return [t2 - t1 for t1, t2 in zip(ts, ts[1:])]
        pre_int, post_int = _intervals(pre), _intervals(post)
        fourth_octets[c] = (pre_oct, post_oct)
        inter_intervals[c] = (pre_int, post_int)

        cond_summary = {
            "n_pre": len(pre),
            "n_post": len(post),
            "fallback_count_final": rs[-1]["fallback_count"] if rs else 0,
            "fallback_active_final": rs[-1]["fallback_active"] if rs else False,
        }
        # KS tests only meaningful for C2 (both populations populated)
        if c == "C2" and pre_oct and post_oct:
            ks_oct = stats.ks_2samp(pre_oct, post_oct)
            ks_int = stats.ks_2samp(pre_int, post_int)
            cond_summary["ks_fourth_octet"] = {
                "statistic": float(ks_oct.statistic),
                "pvalue": float(ks_oct.pvalue),
            }
            cond_summary["ks_inter_interval"] = {
                "statistic": float(ks_int.statistic),
                "pvalue": float(ks_int.pvalue),
            }
        summary["conditions"][c] = cond_summary

    # ---- Figure ----
    fig, axes = plt.subplots(3, 1, figsize=(8, 9), constrained_layout=True)

    # Panel 1: vIP fourth-octet over time per condition
    ax1 = axes[0]
    markers = {"C1": "o", "C2": "x", "C3": "s"}
    for m in metas:
        c = m["condition"]
        rs = records[c]
        rs_plot = [r for r in rs if r["ts"] >= m["T0"] and r.get("new_vip") is not None]
        ts = [(r["ts"] - m["T0"]) for r in rs_plot]
        oct_ = [int(r["new_vip"].split(".")[3]) for r in rs_plot]
        ax1.scatter(ts, oct_, s=8, marker=markers[c],
                    label=f"{c}: {CONDITIONS[c]['label']}", alpha=0.5)
    ax1.axvline(metas[0]["T1"] - metas[0]["T0"], color="k", linestyle="--",
                label="T1 (failure)")
    ax1.set_ylabel("vIP fourth octet")
    ax1.set_xlabel("Seconds since T0")
    ax1.set_title("Panel 1: vIP assignments over time")
    ax1.legend(loc="best", fontsize=8)

    # Panel 2: ECDF of inter-mutation intervals for C2 pre vs post
    ax2 = axes[1]
    if "C2" in inter_intervals:
        pre_int, post_int = inter_intervals["C2"]
        for data, label, style in [(pre_int, "C2 pre", "-"),
                                    (post_int, "C2 post", "--")]:
            if not data:
                continue
            xs = sorted(data)
            ys = [(i + 1) / len(xs) for i in range(len(xs))]
            ax2.plot(xs, ys, linestyle=style, label=label)
        ks = summary["conditions"]["C2"].get("ks_inter_interval", {})
        if ks:
            ax2.set_title(
                f"Panel 2: C2 inter-mutation interval ECDF "
                f"(KS p={ks['pvalue']:.3f})"
            )
        else:
            ax2.set_title("Panel 2: C2 inter-mutation interval ECDF")
        ax2.set_xlabel("Interval (seconds)")
        ax2.set_ylabel("Cumulative probability")
        ax2.legend(loc="best", fontsize=8)

    # Panel 3: Mutation count vs time, C2 vs C3
    ax3 = axes[2]
    for c in ("C2", "C3"):
        m = next((x for x in metas if x["condition"] == c), None)
        if m is None: continue
        rs = sorted(records[c], key=lambda r: r["ts"])
        rs = [r for r in rs if r["ts"] >= m["T0"]]
        ts = [(r["ts"] - m["T0"]) for r in rs]
        counts = list(range(1, len(rs) + 1))
        ax3.plot(ts, counts, label=f"{c}: {CONDITIONS[c]['label']}")
    if metas:
        ax3.axvline(metas[0]["T1"] - metas[0]["T0"], color="k", linestyle="--",
                    label="T1 (failure)")
    ax3.set_xlabel("Seconds since T0")
    ax3.set_ylabel("Cumulative mutations")
    ax3.set_title("Panel 3: Cumulative mutation count, C2 vs C3")
    ax3.legend(loc="best", fontsize=8)

    fig_path_pdf = os.path.join(FIGURES_DIR, "fig_s5_silent_degradation.pdf")
    fig_path_png = os.path.join(FIGURES_DIR, "fig_s5_silent_degradation.png")
    fig.savefig(fig_path_pdf)
    fig.savefig(fig_path_png, dpi=300)
    plt.close(fig)

    summary_path = os.path.join(
        RESULTS_DIR, f"s5_summary_{_ts()}.json"
    )
    summary["figure_pdf"] = fig_path_pdf
    summary["figure_png"] = fig_path_png
    summary["sources"] = [m["timestamp"] for m in metas]
    with open(summary_path, "w") as f:
        json.dump(summary, f, indent=2)
    print(f"\nSummary written: {summary_path}")
    print(f"Figure: {fig_path_pdf}")
    return summary


def main():
    args = parse_args()
    if args.run_all_conditions or args.condition == "all":
        target_conditions = ["C1", "C2", "C3"]
    else:
        target_conditions = [args.condition]

    if args.analyze_only:
        # Load matching metadata files
        metas = []
        for c in ("C1", "C2", "C3"):
            for fname in os.listdir(RESULTS_DIR):
                if fname.startswith(f"s5_metadata_{c}_{args.analyze_only}"):
                    with open(os.path.join(RESULTS_DIR, fname)) as f:
                        metas.append(json.load(f))
                    break
        if not metas:
            print(f"No matching runs found for prefix {args.analyze_only}")
            return 1
    else:
        metas = []
        for c in target_conditions:
            try:
                m = run_condition(c, args)
                metas.append(m)
            except Exception as e:
                print(f"Condition {c} failed: {e}")
                raise

    if len(metas) >= 1 and any(m["condition"] == "C2" for m in metas):
        analyze_and_plot(metas)
    else:
        print("Skipping analysis (C2 not present)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
