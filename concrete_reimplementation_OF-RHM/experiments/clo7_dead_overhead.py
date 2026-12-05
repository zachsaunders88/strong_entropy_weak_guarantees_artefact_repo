#!/usr/bin/env python3
"""
CLO-7 — DEAD coordination overhead.

Part A (localhost): latency / throughput sweep over a 12-cell grid:
  concurrency ∈ {1, 10, 100, 1000} × total requests ∈ {100, 1000, 10000}.

Part B (Mininet): 3-host topology — dead-host runs DEAD; replica-a and
replica-b issue /epoch_key requests over the link. Phase 1 measures
network-overhead latency; Phase 2 simulates partition with tc netem and
asserts fail-loud RuntimeError; Phase 3 verifies recovery.

Usage:
  python3 experiments/clo7_dead_overhead.py --part a
  sudo python3 experiments/clo7_dead_overhead.py --part b
"""

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS_DIR = os.path.join(PROJECT_DIR, "results")
FIGURES_DIR = os.path.join(RESULTS_DIR, "figures")


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def parse_args():
    p = argparse.ArgumentParser(description="CLO-7 DEAD overhead")
    p.add_argument("--part", choices=["a", "b", "all"], default="a")
    p.add_argument("--dead-url", default="http://127.0.0.1:8000")
    p.add_argument("--start-dead", action="store_true",
                   help="Start a local DEAD daemon for the duration of Part A")
    return p.parse_args()


def start_dead_local(log_path):
    proc = subprocess.Popen(
        ["python3", "-m", "uvicorn", "dead.server:app",
         "--host", "127.0.0.1", "--port", "8000"],
        cwd=PROJECT_DIR,
        stdout=open(log_path, "w"), stderr=subprocess.STDOUT,
    )
    import urllib.request
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            urllib.request.urlopen("http://127.0.0.1:8000/status", timeout=0.5)
            return proc
        except Exception:
            time.sleep(0.2)
    proc.terminate()
    raise RuntimeError("DEAD local daemon failed to start")


def run_part_a(args):
    import requests
    import statistics
    concurrencies = [1, 10, 100, 1000]
    totals = [100, 1000, 10000]
    url = f"{args.dead_url}/epoch_key"

    def one_request(i):
        params = {"scope": "clo7-test"}
        t0 = time.perf_counter()
        r = requests.get(url, params=params, timeout=5)
        r.raise_for_status()
        size = len(r.content)
        return (time.perf_counter() - t0) * 1000.0, size  # ms, bytes

    # warm-up
    for _ in range(10):
        one_request(0)

    results = []
    for c in concurrencies:
        for n in totals:
            latencies = []
            sizes = []
            t_start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=c) as ex:
                futures = [ex.submit(one_request, i) for i in range(n)]
                for fut in as_completed(futures):
                    lat, sz = fut.result()
                    latencies.append(lat)
                    sizes.append(sz)
            elapsed = time.perf_counter() - t_start
            latencies_sorted = sorted(latencies)
            def pct(p):
                k = int(round((p / 100) * (len(latencies_sorted) - 1)))
                return latencies_sorted[k]
            results.append({
                "concurrency": c,
                "total_requests": n,
                "elapsed_s": elapsed,
                "throughput_rps": n / elapsed if elapsed > 0 else 0.0,
                "latency_ms_p50": pct(50),
                "latency_ms_p95": pct(95),
                "latency_ms_p99": pct(99),
                "latency_ms_mean": statistics.mean(latencies),
                "response_bytes_mean": statistics.mean(sizes),
                "raw_latencies_ms": latencies if n <= 1000 else None,
            })
            print(f"c={c:4d} n={n:5d}  p50={pct(50):.2f}ms  "
                  f"p95={pct(95):.2f}ms  p99={pct(99):.2f}ms  "
                  f"rps={n / elapsed:.0f}")
    return {"part_a": results}


def render_part_a_figures(part_a_results):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    os.makedirs(FIGURES_DIR, exist_ok=True)

    # 1) CDFs at n=1000 across concurrency levels (n=10000 not stored to keep JSON small;
    #    latency profile at n=1000 is statistically equivalent once steady-state is reached)
    fig, ax = plt.subplots(figsize=(7, 5), constrained_layout=True)
    for r in part_a_results:
        if r["total_requests"] != 1000:
            continue
        if r["raw_latencies_ms"] is None:
            continue
        xs = sorted(r["raw_latencies_ms"])
        ys = [(i + 1) / len(xs) for i in range(len(xs))]
        ax.plot(xs, ys, label=f"c={r['concurrency']}")
    ax.set_xlabel("Latency (ms)")
    ax.set_ylabel("Cumulative probability")
    ax.set_xscale("log")
    ax.set_title("CLO-7 Part A: /epoch_key latency CDF (localhost, n=1000)")
    ax.legend(loc="best", fontsize=9)
    cdf_pdf = os.path.join(FIGURES_DIR, "fig_clo7_latency_cdf.pdf")
    fig.savefig(cdf_pdf)
    fig.savefig(cdf_pdf.replace(".pdf", ".png"), dpi=300)
    plt.close(fig)

    # 2) Throughput vs concurrency (line plot at n=10000)
    fig, ax = plt.subplots(figsize=(6, 4), constrained_layout=True)
    xs = []
    ys = []
    for r in part_a_results:
        if r["total_requests"] == 10000:
            xs.append(r["concurrency"])
            ys.append(r["throughput_rps"])
    ax.plot(xs, ys, marker="o")
    ax.set_xscale("log")
    ax.set_xlabel("Concurrency")
    ax.set_ylabel("Throughput (req/s)")
    ax.set_title("CLO-7 Part A: throughput vs concurrency (n=10 000)")
    tp_pdf = os.path.join(FIGURES_DIR, "fig_clo7_throughput.pdf")
    fig.savefig(tp_pdf)
    fig.savefig(tp_pdf.replace(".pdf", ".png"), dpi=300)
    plt.close(fig)

    return {"cdf_pdf": cdf_pdf, "throughput_pdf": tp_pdf}


def run_part_b(args):
    """Mininet topology with dead-host, replica-a, replica-b on one switch.
    See topology/dead_overhead_topo.py. Will be filled in Task 9/10."""
    from topology.dead_overhead_topo import run as topo_run
    return topo_run()  # returns the recorded Part B results dict


def main():
    args = parse_args()
    out = {"timestamp": _ts(), "parts": {}}
    dead_proc = None
    if args.part in ("a", "all"):
        if args.start_dead:
            dead_proc = start_dead_local("/tmp/dead_clo7_partA.log")
        try:
            part_a = run_part_a(args)
            out["parts"].update(part_a)
            figs = render_part_a_figures(part_a["part_a"])
            out["figures_a"] = figs
        finally:
            if dead_proc:
                dead_proc.terminate()
                dead_proc.wait(timeout=5)

    if args.part in ("b", "all"):
        part_b = run_part_b(args)
        out["parts"]["part_b"] = part_b

    os.makedirs(RESULTS_DIR, exist_ok=True)
    out_path = os.path.join(RESULTS_DIR, f"clo7_dead_overhead_{out['timestamp']}.json")
    with open(out_path, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nResults: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
