#!/usr/bin/env python3
"""
Sample CPU time and RSS of the testbed's processes (NET-5).

Roles are pgrep -f patterns; every sample records, per role, the summed
user+system CPU seconds and RSS of its processes (children included), so CPU
cost is reported as core-seconds over a window, not a percentage.

  python3 tools/resource_sampler.py --out res.jsonl --duration 3600 \
      --role replicas=ofrhm_v2_app.py --role dead='uvicorn dead.server' \
      --role ovs=ovs-vswitchd --role dns=dns_server.py

As a library: Sampler(roles).start(); ...; Sampler.stop(); summarise(path, t0, t1).
"""

import argparse
import json
import subprocess
import threading
import time

import psutil


def _pids(pattern):
    out = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True).stdout
    return [int(p) for p in out.split()]


def _measure(pids):
    # Each process once: services start as sudo -> sudo -u <user> -> python3, and
    # all three match the pattern, so summing each match with its descendants
    # counted the python process three times.
    procs = {}
    for pid in pids:
        try:
            p = psutil.Process(pid)
            for q in [p] + p.children(recursive=True):
                procs[q.pid] = q
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    cpu = rss = 0.0
    for q in procs.values():
        try:
            t = q.cpu_times()
            cpu += t.user + t.system
            rss += q.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return dict(cpu_s=cpu, rss_mb=rss / 2**20, procs=len(procs))


class Sampler:
    def __init__(self, roles: dict, out: str, interval_s: float = 1.0):
        self.roles, self.out, self.interval_s = roles, out, interval_s
        self._stop = threading.Event()
        self._thread = None

    def _loop(self):
        pids = {}
        with open(self.out, "a", buffering=1) as f:
            while not self._stop.is_set():
                rec = dict(ts=time.time())
                for role, pattern in self.roles.items():
                    # Re-resolve every 10 s so restarted processes are picked up.
                    if role not in pids or int(rec["ts"]) % 10 == 0:
                        pids[role] = _pids(pattern)
                    rec[role] = _measure(pids[role])
                f.write(json.dumps(rec) + "\n")
                self._stop.wait(self.interval_s)

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join()


def summarise(path: str, t0: float = None, t1: float = None) -> dict:
    """CPU core-seconds used and mean/max RSS per role between t0 and t1."""
    recs = [json.loads(l) for l in open(path)]
    recs = [r for r in recs if (t0 is None or r["ts"] >= t0) and (t1 is None or r["ts"] <= t1)]
    if len(recs) < 2:
        return {}
    roles = [k for k in recs[0] if k != "ts"]
    span = recs[-1]["ts"] - recs[0]["ts"]
    out = dict(window_s=span)
    for role in roles:
        cpu = recs[-1][role]["cpu_s"] - recs[0][role]["cpu_s"]
        rss = [r[role]["rss_mb"] for r in recs]
        out[role] = dict(cpu_core_s=cpu, cpu_core_s_per_h=cpu / span * 3600 if span else 0.0,
                         rss_mb_mean=sum(rss) / len(rss), rss_mb_max=max(rss))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", required=True)
    p.add_argument("--duration", type=float, default=60)
    p.add_argument("--interval", type=float, default=1.0)
    p.add_argument("--role", action="append", default=[], help="name=pgrep pattern")
    args = p.parse_args()
    roles = dict(r.split("=", 1) for r in args.role)
    s = Sampler(roles, args.out, args.interval).start()
    time.sleep(args.duration)
    s.stop()
    print(json.dumps(summarise(args.out), indent=2))


if __name__ == "__main__":
    main()
