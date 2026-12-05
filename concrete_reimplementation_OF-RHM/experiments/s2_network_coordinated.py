#!/usr/bin/env python3
"""
E19: S2 with real controller replicas sharing one vIP pool at the network
layer, uncoordinated (B1), DEAD v1.1 slot (B2) and DEAD v2.0 lanes (B3).

k = 5 replicas, m = 1, T = 2 (reuse window 2 I), per-host firing (B1, B3)
or shared poll (B2), I = 2 s, n = 9 and 25 (first n addresses of the pool).
Ten runs of 200 intervals per cell.

Ground truth: the replicas' state files sampled every 50 ms; the asynchronous
collision metric (GLB-2) is the fraction of samples in which any vIP is held
by two hosts. Network observable: a prober in the client namespace requests
each host's resolved vIP every 100 ms; an answer from another backend is a
misdelivery. Misdeliveries are also split by whether the ground truth showed
a collision at that moment, since mutation races alone can misdeliver too.

Logical-model expectation (E5/E6): n = 9: 74.3 / 61.9 / 2.12%; n = 25:
34.4 / 25.5 / 0%. Approximate: E5 drew each host's delay from U[0, I/2],
while here B1 and B3 run the deployed per-host firing (R = I/4) and B2 the
shared poll, so a gap between the two is a scheduler effect to report, not
necessarily a discrepancy.

  sudo python3 experiments/s2_network_coordinated.py [--runs 10 --intervals 200]
"""

import argparse
import bisect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import Checkpoint, t_interval, write_result  # noqa: E402
from cost_testbed import TestbedRun  # noqa: E402

EXPECTED = {("B1", 9): 74.3, ("B2", 9): 61.9, ("B3", 9): 2.12,
            ("B1", 25): 34.4, ("B2", 25): 25.5, ("B3", 25): 0.0}


def one_run(config, n, k, interval_s, intervals, raw, tag):
    with TestbedRun(config, k=k, m=1, interval_s=interval_s, raw_dir=raw, tag=tag, pool_size=n,
                    state_sample_s=0.05, warmup_s=10 * interval_s) as run:
        run.start_probe(rate=10.0)
        run.measure(intervals * interval_s)
    d = run.collect()
    state = d["state"]
    coll = [s for s in state if s["dup"]]
    times = [s["ts"] for s in state]
    dup_at = [bool(s["dup"]) for s in state]

    def colliding(ts):
        i = bisect.bisect_right(times, ts) - 1
        return dup_at[i] if i >= 0 else False

    ok = [p for p in d["probe"] if p.get("ok")]
    for p in ok:
        p["mis"] = p.get("served_by") != "h" + p["host"].split("-")[1]
        p["coll"] = colliding(p["ts"])
    mis = [p for p in ok if p["mis"]]
    in_coll = [p for p in ok if p["coll"]]
    out_coll = [p for p in ok if not p["coll"]]
    mis_in = sum(1 for p in in_coll if p["mis"])
    return dict(config=config, n=n, samples=len(state),
                collision_pct=100 * len(coll) / len(state) if state else None,
                unserved_pct=100 * sum(s["unserved"] for s in state) / max(1, sum(s["total"] for s in state)),
                probes=len(d["probe"]), probe_ok=len(ok),
                misdelivery_pct=100 * len(mis) / len(ok) if ok else None,
                misdelivery_in_collision_pct=100 * mis_in / len(in_coll) if in_coll else None,
                misdelivery_outside_collision_pct=100 * (len(mis) - mis_in) / len(out_coll) if out_coll else None)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--configs", default="B1,B2,B3")
    p.add_argument("--pools", default="9,25")
    p.add_argument("--k", type=int, default=5)
    p.add_argument("--interval", type=float, default=2.0)
    p.add_argument("--intervals", type=int, default=200)
    p.add_argument("--runs", type=int, default=10)
    args = p.parse_args()
    ck = Checkpoint("e19", args)
    pools, configs = [int(x) for x in args.pools.split(",")], args.configs.split(",")
    est = (args.intervals + 10) * args.interval + 150
    # Cells interleave by round, so a stop between sittings falls between rounds.
    res = {}
    for i in range(args.runs):
        for n in pools:
            for config in configs:
                tag = f"{config}_n{n}_{i}"
                res[tag] = ck.run(tag, lambda: one_run(config, n, args.k, args.interval, args.intervals,
                                                       ck.raw, tag), est)
    cells = []
    for n in pools:
        for config in configs:
            runs = [res[f"{config}_n{n}_{i}"] for i in range(args.runs)]
            cell = dict(config=config, n=n, runs=runs, logical_expectation_pct=EXPECTED.get((config, n)))
            for key in ("collision_pct", "unserved_pct", "misdelivery_pct", "misdelivery_in_collision_pct",
                        "misdelivery_outside_collision_pct"):
                cell[key] = t_interval([r[key] for r in runs])
            c = cell["collision_pct"]
            exp = cell["logical_expectation_pct"]
            cell["within_interval_of_logical"] = (exp is not None and c["lo"] is not None
                                                  and c["lo"] <= exp <= c["hi"])
            cells.append(cell)
            print(f"n={n} {config}: collision {c['mean']:.2f}% [{c['lo']:.2f}, {c['hi']:.2f}] "
                  f"(logical {exp}%), misdelivery {cell['misdelivery_pct']['mean']}")
    ck.finish(write_result("e19_s2_network_coordinated", dict(k=args.k, interval_s=args.interval,
                                                             intervals=args.intervals, runs=args.runs,
                                                             cells=cells, raw_dir=ck.raw,
                                                             checkpoint=ck.meta())))


if __name__ == "__main__":
    main()
