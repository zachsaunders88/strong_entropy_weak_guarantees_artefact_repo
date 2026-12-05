#!/usr/bin/env python3
"""
E15 part 1: does DEAD's load follow the model rate = a * (k m / I) + b * k?

Sweeps k (replicas), m (hosts per replica) and I for B3 and B4 on the
testbed, measuring DEAD requests per second (controller-side counters) and
DEAD CPU. Fits a (requests per host mutation) and b (requests per replica
second) by least squares and reports the residuals. Part 2 (capacity) is
cost_e15_capacity.py and needs no testbed.

The pool is sized to stay above the capacity bound, n >= 1.5 L (m + T).
k m is capped at 240 (backend rIPs are 10.0.0.1 to .253).

  sudo python3 experiments/cost_e15_scaling.py [--runs 3 --duration 180]
"""

import argparse
import itertools
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import Checkpoint, counter_delta, t_interval, write_result  # noqa: E402
from cost_testbed import TestbedRun  # noqa: E402

POOLS = [("10.0.1.0/24", 254), ("10.0.2.0/23", 510), ("10.0.4.0/22", 1022)]


def pool_for(k, m, T=2):
    need = 1.5 * k * (m + T)
    for cidr, n in POOLS:
        if n >= need:
            return cidr
    raise ValueError(f"no pool large enough for k={k}, m={m}")


def fit(points):
    """Least squares for y = a x1 + b x2 (no intercept)."""
    s11 = sum(x1 * x1 for x1, _, _ in points)
    s22 = sum(x2 * x2 for _, x2, _ in points)
    s12 = sum(x1 * x2 for x1, x2, _ in points)
    s1y = sum(x1 * y for x1, _, y in points)
    s2y = sum(x2 * y for _, x2, y in points)
    det = s11 * s22 - s12 * s12
    if not det:
        return None
    a = (s1y * s22 - s2y * s12) / det
    b = (s2y * s11 - s1y * s12) / det
    resid = [y - (a * x1 + b * x2) for x1, x2, y in points]
    ss_res = sum(r * r for r in resid)
    mean_y = sum(y for _, _, y in points) / len(points)
    ss_tot = sum((y - mean_y) ** 2 for _, _, y in points)
    return dict(a_req_per_mutation=a, b_req_per_replica_s=b,
                r2=1 - ss_res / ss_tot if ss_tot else None,
                max_abs_resid=max(abs(r) for r in resid))


def one_run(config, k, m, I, duration_s, raw, tag):
    with TestbedRun(config, k=k, m=m, interval_s=I, raw_dir=raw, tag=tag, pool_cidr=pool_for(k, m)) as run:
        h0 = sum(run.tb.health(r).get("mutations", 0) for r in range(k))
        t0, t1 = run.measure(duration_s)
        h1 = sum(run.tb.health(r).get("mutations", 0) for r in range(k))
    d = run.collect()
    w = t1 - t0
    c = counter_delta(d["all_cost"], t0, t1)
    return dict(dead_rps=sum(v for n, v in c.items() if n.startswith("dead:")) / w,
                mutations_per_s=(h1 - h0) / w,
                dead_cpu_core_s_per_h=d["resources"].get("dead", {}).get("cpu_core_s_per_h"),
                by_endpoint={n: v / w for n, v in c.items() if n.startswith("dead:")})


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--configs", default="B3,B4")
    p.add_argument("--k", default="1,2,5,8")
    p.add_argument("--m", default="1,8,30")
    p.add_argument("--intervals", default="2,30")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--duration", type=float, default=180)
    args = p.parse_args()
    ck = Checkpoint("e15_scaling", args)
    configs = args.configs.split(",")
    grid = [(k, m, I) for k, m, I in itertools.product([int(x) for x in args.k.split(",")],
                                                       [int(x) for x in args.m.split(",")],
                                                       [float(x) for x in args.intervals.split(",")])
            if k * m <= 240]
    # The whole sweep runs once per round, so a stop between sittings falls between rounds.
    res = {}
    for i in range(args.runs):
        for config in configs:
            for k, m, I in grid:
                tag = f"{config}_k{k}_m{m}_I{I:g}_{i}"
                res[tag] = ck.run(tag, lambda: one_run(config, k, m, I, args.duration, ck.raw, tag),
                                  args.duration + 150)
    cells = []
    for config in configs:
        pts = []
        for k, m, I in grid:
            runs = [res[f"{config}_k{k}_m{m}_I{I:g}_{i}"] for i in range(args.runs)]
            cell = dict(config=config, k=k, m=m, interval_s=I, runs=runs,
                        dead_rps=t_interval([r["dead_rps"] for r in runs]),
                        mutations_per_s=t_interval([r["mutations_per_s"] for r in runs]),
                        dead_cpu_core_s_per_h=t_interval([r["dead_cpu_core_s_per_h"] for r in runs]))
            cells.append(cell)
            pts.append((cell["mutations_per_s"]["mean"], k, cell["dead_rps"]["mean"]))
            print(f"{config} k={k} m={m} I={I:g}: {cell['dead_rps']['mean']:.2f} DEAD req/s at "
                  f"{cell['mutations_per_s']['mean']:.2f} mutations/s")
        model = fit(pts)
        if model:
            print(f"{config}: {model['a_req_per_mutation']:.2f} req per mutation + "
                  f"{model['b_req_per_replica_s']:.2f} req per replica-second (R^2 {model['r2']:.3f})")
        cells.append(dict(config=config, model=model))
    ck.finish(write_result("e15_scaling", dict(runs=args.runs, duration_s=args.duration, cells=cells,
                                               raw_dir=ck.raw, checkpoint=ck.meta())))


if __name__ == "__main__":
    main()
