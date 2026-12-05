#!/usr/bin/env python3
"""
E13: per-mutation cost breakdown on the real controller (k = 1, m = 8).

For B1 to B4 at I = 2 s (stress) and 30 s: the stages of one mutation
(local allocation, DEAD time inside the mutation, flow-mod send, switch
commit by barrier, state write), DEAD calls and OpenFlow messages per
mutation, and controller and DEAD CPU per mutation. A client probes every
host once a second so the deletes remove live rules.

Also the instrumentation check: B1 at I = 2 s with the cost meter on and
off, compared by controller CPU per mutation (mutations counted from
/health, which does not depend on the meter).

Writes the measured B4 request mix (--mix-out) for E15.

  sudo python3 experiments/cost_e13_mutation_breakdown.py [--runs 10 --duration 300]
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import Checkpoint, counter_delta, mutation_stats, t_interval, write_result  # noqa: E402
from cost_testbed import TestbedRun  # noqa: E402


def one_run(config, interval_s, duration_s, raw, tag, m, meter=True):
    extra = {} if meter else dict(OFRHM_COSTMETER="")
    with TestbedRun(config, k=1, m=m, interval_s=interval_s, raw_dir=raw, tag=tag,
                    extra_env=extra) as run:
        run.start_probe(rate=1.0)
        h0 = run.tb.health(0).get("mutations", 0)
        t0, t1 = run.measure(duration_s)
        h1 = run.tb.health(0).get("mutations", 0)
    data = run.collect()
    muts = max(0, h1 - h0)
    window = t1 - t0
    res = data["resources"]
    out = dict(config=config, interval_s=interval_s, window_s=window, mutations=muts,
               ctl_cpu_ms_per_mut=(res["replicas"]["cpu_core_s"] / muts * 1000) if muts else None,
               dead_cpu_ms_per_mut=(res["dead"]["cpu_core_s"] / muts * 1000) if muts and "dead" in res else None,
               ctl_rss_mb=res["replicas"]["rss_mb_mean"], resources=res)
    if meter:
        out["stages"] = mutation_stats(data["cost"])
        counters = counter_delta(data["all_cost"], t0, t1)
        out["counters"] = counters
        out["per_mutation"] = {k: v / muts for k, v in counters.items()} if muts else {}
        dead_in = [r["dead_calls"] for r in data["cost"] if r.get("type") == "mutation" and r.get("ok")]
        out["dead_calls_in_mutation"] = sum(dead_in) / len(dead_in) if dead_in else 0.0
    return out


def mix_from(runs, interval_s, m):
    """
    Per-mutation and per-replica-second DEAD request rates from B4 runs
    (k = 1). /entropy_int draws are split by purpose: fire (the next
    deadline's J) and pick (the address) scale with mutations, poll (the
    wake cap) and restore with replicas.
    """
    per_mut, per_rep = {}, {}
    for r in runs:
        w, n, c = r["window_s"], r["mutations"], r["counters"]
        if not n:
            continue
        per_mut.setdefault("entropy_int", []).append((c.get("draw:fire", 0) + c.get("draw:pick", 0)) / n)
        per_rep.setdefault("entropy_int", []).append((c.get("draw:poll", 0) + c.get("draw:restore", 0)) / w)
        per_rep.setdefault("epoch_keys", []).append(c.get("dead:/epoch_keys", 0) / w)
        per_rep.setdefault("lease_renew", []).append(c.get("dead:/lane_lease/renew", 0) / w)
    avg = lambda v: sum(v) / len(v) if v else 0.0
    return dict(per_mutation={k: avg(v) for k, v in per_mut.items()},
                per_replica_per_s={k: avg(v) for k, v in per_rep.items()},
                source=f"E13 B4, I={interval_s:g} s, m={m}, k=1")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--configs", default="B1,B2,B3,B4")
    p.add_argument("--intervals", default="2,30")
    p.add_argument("--runs", type=int, default=10)
    p.add_argument("--duration", type=float, default=300)
    p.add_argument("--m", type=int, default=8)
    p.add_argument("--overhead-runs", type=int, default=5)
    p.add_argument("--mix-out", default=None)
    args = p.parse_args()
    ck = Checkpoint("e13", args)
    est = args.duration + 150
    intervals = [float(x) for x in args.intervals.split(",")]
    configs = args.configs.split(",")
    # One round is every cell once, so a stop between sittings falls between rounds.
    res = {}
    for i in range(args.runs):
        for interval in intervals:
            for config in configs:
                tag = f"{config}_I{interval:g}_{i}"
                r = res[tag] = ck.run(tag, lambda: one_run(config, interval, args.duration, ck.raw, tag, args.m), est)
                st = r.get("stages", {})
                print(f"{config} I={interval:g} run {i}: {r['mutations']} mutations, "
                      f"ctl {r['ctl_cpu_ms_per_mut'] or 0:.2f} ms CPU/mut, "
                      f"total median {st.get('total_s', {}).get('median') or 0:.2f} ms, "
                      f"barrier median {st.get('barrier_s', {}).get('median') or 0:.2f} ms")
    cells = []
    for interval in intervals:
        for config in configs:
            runs = [res[f"{config}_I{interval:g}_{i}"] for i in range(args.runs)]
            cell = dict(config=config, interval_s=interval, runs=runs)
            for key in ("ctl_cpu_ms_per_mut", "dead_cpu_ms_per_mut", "ctl_rss_mb", "dead_calls_in_mutation"):
                cell[key] = t_interval([r.get(key) for r in runs])
            for stage in ("local_s", "dead_s", "flowmod_send_s", "barrier_s", "state_write_s", "total_s"):
                cell[f"{stage}_median_ms"] = t_interval([r["stages"][stage]["median"] for r in runs])
                cell[f"{stage}_p99_ms"] = t_interval([r["stages"][stage]["p99"] for r in runs])
            keys = sorted({k for r in runs for k in r.get("per_mutation", {})})
            cell["per_mutation"] = {k: t_interval([r["per_mutation"].get(k, 0) for r in runs]) for k in keys}
            cells.append(cell)
            if config == "B4" and args.mix_out:
                with open(args.mix_out, "w") as f:
                    json.dump(mix_from(runs, interval, args.m), f, indent=2)

    # Meter on and off alternate, so drift between them cancels.
    ovr = {}
    for i in range(args.overhead_runs):
        for meter in (True, False):
            tag = f"overhead_{'on' if meter else 'off'}_{i}"
            ovr[tag] = ck.run(tag, lambda: one_run("B1", 2.0, args.duration, ck.raw, tag, args.m, meter), est)
    overhead = []
    for meter in (True, False):
        rs = [ovr[f"overhead_{'on' if meter else 'off'}_{i}"] for i in range(args.overhead_runs)]
        overhead.append(dict(meter=meter, ctl_cpu_ms_per_mut=t_interval([r["ctl_cpu_ms_per_mut"] for r in rs])))
    on, off = overhead[0]["ctl_cpu_ms_per_mut"]["mean"], overhead[1]["ctl_cpu_ms_per_mut"]["mean"]
    if on and off:
        print(f"Meter overhead: {100 * (on - off) / off:+.1f}% controller CPU per mutation")
    ck.finish(write_result("e13_mutation_breakdown", dict(m=args.m, duration_s=args.duration, runs=args.runs,
                                                          cells=cells, overhead=overhead, raw_dir=ck.raw,
                                                          checkpoint=ck.meta())))


if __name__ == "__main__":
    main()
