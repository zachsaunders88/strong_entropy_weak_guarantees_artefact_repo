"""
Cost of the drifting-lane partition (EV-15).

Times a cold lane_of(e) (new partition, keys already fetched), a warm one
(next epoch, previous epoch cached) and recent_arrivals over a 2-epoch
quarantine, at n = 9, 25, 249, k = 5 (k = 3 at n = 9), W = 120 and S at the
mixing floor. Keys come from a local HMAC schedule, so no HTTP is timed.

Usage: python3 tests/bench_lane_derivation.py [--json out.json]
"""

import argparse
import ipaddress
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from controller.dead.epoch import HMACKeySchedule
from controller.lanes import DriftingLanePartition

W = 120
SETTINGS = [(9, 3), (25, 5), (249, 5)]


def _pool(n):
    net = ipaddress.ip_network("10.0.0.0/16")
    return [str(net[i + 6]) for i in range(n)]


def _partition(n, k, schedule):
    swaps = DriftingLanePartition.mixing_floor(n) / W
    keys = lambda s, e: [schedule.key("bench", x) for x in range(s, e + 1)]
    part = DriftingLanePartition(_pool(n), k, swaps, W, keys_for=keys)
    part._ensure_keys(800, 1_100)        # fetch outside the timed region
    return part


def bench(reps=30):
    schedule = HMACKeySchedule(bytes(32))
    rows = []
    for n, k in SETTINGS:
        cold, warm, arrivals = [], [], []
        for r in range(reps):
            e = 1_000 + r
            part = _partition(n, k, schedule)
            t0 = time.perf_counter(); part.lane_of(e); cold.append(time.perf_counter() - t0)
            t0 = time.perf_counter(); part.lane_of(e + 1); warm.append(time.perf_counter() - t0)
            part = _partition(n, k, schedule)
            t0 = time.perf_counter(); part.recent_arrivals(0, e, e - 2); arrivals.append(time.perf_counter() - t0)
        rows.append(dict(n=n, k=k, W=W, S=round(DriftingLanePartition.mixing_floor(n) / W, 3),
                         cold_ms=statistics.median(cold) * 1e3,
                         warm_ms=statistics.median(warm) * 1e3,
                         arrivals_ms=statistics.median(arrivals) * 1e3))
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    args = ap.parse_args()
    rows = bench()
    for row in rows:
        print("n={n:4d} k={k} S={S:6.3f}  cold {cold_ms:8.3f} ms  warm {warm_ms:8.3f} ms  "
              "arrivals(2 epochs) {arrivals_ms:8.3f} ms".format(**row))
    if args.json:
        with open(args.json, "w") as f:
            json.dump(dict(python=sys.version.split()[0], rows=rows), f, indent=2)
