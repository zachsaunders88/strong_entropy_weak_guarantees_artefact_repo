#!/usr/bin/env python3
"""
E12: DEAD v2.0 endpoint cost.

For every v2.0 endpoint and concurrency level: latency (p50/p95/p99),
throughput and DEAD server CPU per request, 10 runs with 95% t-intervals.
Plus the EMN alone: microseconds per 32-byte draw against os.urandom.

  python3 experiments/cost_e12_dead_endpoints.py --where local [--pin-dead 2 --pin-client 4-7]
  sudo python3 experiments/cost_e12_dead_endpoints.py --where link

local: DEAD and client on this machine (taskset pinning if given).
link:  DEAD on the testbed's dead host, client in ctl0, one hop apart.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import PROJECT_DIR, new_secret, t_interval, write_result  # noqa: E402

ENDPOINTS = ["entropy_int", "epoch_key", "epoch_keys", "health",
             "lease_acquire", "lease_renew", "lease_release"]
CLIENT = os.path.join(PROJECT_DIR, "experiments", "cost_dead_client.py")


def _taskset(cpus):
    return ["taskset", "-c", cpus] if cpus and shutil.which("taskset") else []


def cpu_seconds(pid):
    import psutil
    try:
        p = psutil.Process(pid)
        procs = [p] + p.children(recursive=True)
        return sum(q.cpu_times().user + q.cpu_times().system for q in procs)
    except Exception:
        return None


def start_local_dead(port, pin, env=None):
    env = {**os.environ, "DEAD_EPOCH_SECRET": new_secret(), "DEAD_EPOCH_LENGTH_S": "30",
           "DEAD_LEASE_FRESH": "1", **(env or {})}
    proc = subprocess.Popen(_taskset(pin) + [sys.executable, "-m", "uvicorn", "dead.server:app",
                                             "--host", "127.0.0.1", "--port", str(port),
                                             "--log-level", "warning"],
                            cwd=PROJECT_DIR, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    import urllib.request
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/status", timeout=0.5)
            return proc
        except Exception:
            time.sleep(0.2)
    proc.terminate()
    raise RuntimeError("DEAD did not start")


def emn_bench(draws=20000, runs=10):
    from shared.v2.dead.emn import EntropyMixingNetwork
    emn = EntropyMixingNetwork()
    per = dict(emn_us=[], urandom_us=[])
    for _ in range(runs):
        t0 = time.perf_counter()
        for _ in range(draws):
            emn.next(context=b"fire:h1")
        per["emn_us"].append((time.perf_counter() - t0) / draws * 1e6)
        t0 = time.perf_counter()
        for _ in range(draws):
            os.urandom(32)
        per["urandom_us"].append((time.perf_counter() - t0) / draws * 1e6)
    out = {k: t_interval(v) for k, v in per.items()}
    out["ratio"] = t_interval([a / b for a, b in zip(per["emn_us"], per["urandom_us"])])
    out["draws_per_run"] = draws
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--where", choices=["local", "link"], default="local")
    p.add_argument("--runs", type=int, default=10)
    p.add_argument("--requests", type=int, default=2000)
    p.add_argument("--concurrency", default="1,10,100")
    p.add_argument("--endpoints", default=",".join(ENDPOINTS))
    p.add_argument("--pin-dead", default=None, help="taskset CPU list for DEAD (local)")
    p.add_argument("--pin-client", default=None, help="taskset CPU list for the client (local)")
    p.add_argument("--port", type=int, default=8020)
    p.add_argument("--skip-emn", action="store_true")
    args = p.parse_args()

    conc = [int(c) for c in args.concurrency.split(",")]
    endpoints = args.endpoints.split(",")
    tb = dead_proc = None
    if args.where == "local":
        dead_proc = start_local_dead(args.port, args.pin_dead)
        url, dead_pid = f"http://127.0.0.1:{args.port}", dead_proc.pid

        def client(cmd):
            return subprocess.run(_taskset(args.pin_client) + cmd, capture_output=True, text=True,
                                  cwd=PROJECT_DIR).stdout
    else:
        from topology.ofrhm_multi_topo import DEAD_IP, DEAD_PORT, Testbed
        tb = Testbed(k=1, m=1).build()
        tb.start_dead(dict(DEAD_EPOCH_SECRET=new_secret(), DEAD_EPOCH_LENGTH_S=30, DEAD_LEASE_FRESH="1"))
        url = f"http://{DEAD_IP}:{DEAD_PORT}"
        dead_pid = tb.pids()["dead"][0]

        def client(cmd):
            return tb.ctls[0].cmd(f"cd {PROJECT_DIR} && {tb._as} " + " ".join(cmd))

    cells = []
    try:
        for ep in endpoints:
            for c in conc:
                runs = []
                for r in range(args.runs):
                    cpu0 = cpu_seconds(dead_pid)
                    out = client(["python3", CLIENT, "--url", url, "--endpoint", ep,
                                  "--concurrency", str(c), "--requests", str(args.requests)]
                                 + (["--raw"] if r == 0 and c == 1 else []))
                    cpu1 = cpu_seconds(dead_pid)
                    try:
                        res = json.loads(out.strip().splitlines()[-1])
                    except Exception:
                        print(f"  {ep} c={c} run {r}: client failed: {out[-300:]}")
                        continue
                    if cpu0 is not None and cpu1 is not None and res["ok"]:
                        res["dead_cpu_us_per_req"] = (cpu1 - cpu0) / res["ok"] * 1e6
                    runs.append(res)
                cell = dict(endpoint=ep, concurrency=c, runs=len(runs),
                            raw_ms=next((x.get("raw_ms") for x in runs if x.get("raw_ms")), None))
                for key in ("p50_ms", "p95_ms", "p99_ms", "mean_ms", "throughput_rps",
                            "dead_cpu_us_per_req", "bytes_mean"):
                    cell[key] = t_interval([x.get(key) for x in runs])
                cell["errors"] = sum(x["errors"] for x in runs)
                cells.append(cell)
                print(f"{ep:14s} c={c:3d}  p50 {cell['p50_ms']['mean']:.2f} ms  "
                      f"p99 {cell['p99_ms']['mean']:.2f} ms  "
                      f"{cell['throughput_rps']['mean']:.0f} rps  "
                      f"cpu {cell['dead_cpu_us_per_req']['mean'] or 0:.0f} us/req  "
                      f"err {cell['errors']}")
    finally:
        if dead_proc:
            dead_proc.terminate()
            dead_proc.wait(timeout=5)
        if tb:
            tb.stop()

    emn = None if args.skip_emn else emn_bench()
    if emn:
        print(f"EMN {emn['emn_us']['mean']:.1f} us/draw, os.urandom {emn['urandom_us']['mean']:.2f} us/draw "
              f"({emn['ratio']['mean']:.0f}x)")
    write_result(f"e12_dead_endpoints_{args.where}",
                 dict(where=args.where, runs=args.runs, requests=args.requests,
                      pin_dead=args.pin_dead, pin_client=args.pin_client, cells=cells, emn=emn))


if __name__ == "__main__":
    main()
