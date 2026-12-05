#!/usr/bin/env python3
"""
Benchmark one DEAD v2.0 endpoint (E12). Runs locally or inside a Mininet
host; prints one JSON summary on stdout.

  python3 experiments/cost_dead_client.py --url http://10.10.0.100:8000 \
      --endpoint entropy_int --concurrency 10 --requests 2000

Endpoints: entropy_int (64 bits, purpose context), epoch_key (v1.1 call),
epoch_keys (the last W keys, W=--window), health, lease_acquire (fresh
8-lane scope per request, so the lane scan is fleet-sized), lease_renew
(one lease per worker, counter increasing), lease_release (pre-acquired).
Each worker keeps one HTTP session, as DeadEntropyProvider does.
"""

import argparse
import json
import sys
import threading
import time
import uuid

import requests


def make_call(endpoint, url, window, run_id):
    """Returns (prepare(worker_session, i), call(worker_session, state, i))."""
    scope = f"bench-{run_id}"

    if endpoint == "entropy_int":
        return None, lambda s, st, i: s.get(f"{url}/entropy_int",
                                            params=dict(bits=64, context="fire:h1"), timeout=5)
    if endpoint == "epoch_key":
        return None, lambda s, st, i: s.get(f"{url}/epoch_key", params=dict(scope=scope), timeout=5)
    if endpoint == "health":
        return None, lambda s, st, i: s.get(f"{url}/health", timeout=5)
    if endpoint == "epoch_keys":
        def prep(s, w):
            e = s.get(f"{url}/epoch_key", params=dict(scope=scope), timeout=5).json()["epoch"]
            return dict(start=max(0, e - window + 1), end=e)
        return prep, lambda s, st, i: s.get(f"{url}/epoch_keys",
                                            params=dict(scope=scope, **st), timeout=5)
    if endpoint == "lease_acquire":
        return None, lambda s, st, i: s.post(f"{url}/lane_lease",
                                             params=dict(scope=f"{scope}-a-{uuid.uuid4().hex}", lanes=8),
                                             timeout=5)
    if endpoint == "lease_renew":
        def prep(s, w):
            g = s.post(f"{url}/lane_lease", params=dict(scope=f"{scope}-r-{w}", lanes=8), timeout=5).json()
            return dict(scope=f"{scope}-r-{w}", lane=g["lane"], token=g["token"], counter=[0])

        def call(s, st, i):
            st["counter"][0] += 1
            return s.post(f"{url}/lane_lease/renew",
                          params=dict(scope=st["scope"], lane=st["lane"], token=st["token"],
                                      counter=st["counter"][0]), timeout=5)
        return prep, call
    if endpoint == "lease_release":
        def call(s, st, i):
            sc = f"{scope}-x-{uuid.uuid4().hex}"
            g = s.post(f"{url}/lane_lease", params=dict(scope=sc, lanes=8), timeout=5).json()
            t0 = time.perf_counter()
            r = s.post(f"{url}/lane_lease/release",
                       params=dict(scope=sc, lane=g["lane"], token=g["token"], counter=1), timeout=5)
            r.elapsed_override = time.perf_counter() - t0
            return r
        return None, call
    raise ValueError(endpoint)


def run(args):
    prep, call = make_call(args.endpoint, args.url.rstrip("/"), args.window, uuid.uuid4().hex[:8])
    per_worker = [args.requests // args.concurrency + (1 if w < args.requests % args.concurrency else 0)
                  for w in range(args.concurrency)]
    latencies, sizes, errors = [], [], []
    lock = threading.Lock()
    barrier = threading.Barrier(args.concurrency + 1)

    def worker(w):
        s = requests.Session()
        st = prep(s, w) if prep else None
        for _ in range(3):                       # warm the connection
            try:
                call(s, st, -1)
            except Exception:
                pass
        barrier.wait()
        lat, sz, err = [], [], 0
        for i in range(per_worker[w]):
            t0 = time.perf_counter()
            try:
                r = call(s, st, i)
                dt = getattr(r, "elapsed_override", None) or (time.perf_counter() - t0)
                if r.status_code >= 400:
                    err += 1
                lat.append(dt * 1000)
                sz.append(len(r.content))
            except Exception:
                err += 1
        with lock:
            latencies.extend(lat)
            sizes.extend(sz)
            errors.append(err)

    threads = [threading.Thread(target=worker, args=(w,)) for w in range(args.concurrency)]
    for t in threads:
        t.start()
    barrier.wait()
    t0 = time.perf_counter()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - t0
    latencies.sort()

    def pct(p):
        if not latencies:
            return None
        return latencies[min(len(latencies) - 1, int(round(p / 100 * (len(latencies) - 1))))]

    return dict(endpoint=args.endpoint, concurrency=args.concurrency, requests=args.requests,
                ok=len(latencies), errors=sum(errors), elapsed_s=elapsed,
                throughput_rps=len(latencies) / elapsed if elapsed else None,
                p50_ms=pct(50), p95_ms=pct(95), p99_ms=pct(99),
                mean_ms=sum(latencies) / len(latencies) if latencies else None,
                bytes_mean=sum(sizes) / len(sizes) if sizes else None,
                raw_ms=latencies if args.raw else None)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--endpoint", required=True)
    p.add_argument("--concurrency", type=int, default=1)
    p.add_argument("--requests", type=int, default=2000)
    p.add_argument("--window", type=int, default=120)
    p.add_argument("--raw", action="store_true")
    args = p.parse_args()
    json.dump(run(args), sys.stdout)


if __name__ == "__main__":
    main()
