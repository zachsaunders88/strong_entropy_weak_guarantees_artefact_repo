#!/usr/bin/env python3
"""
E14: steady-state resource use, k = 5, m = 8, I = 30 s, B0 to B4.

Per configuration: CPU core-seconds per hour and RSS of the controllers,
DEAD, ovs-vswitchd and the DNS server; DEAD requests per second; OpenFlow
messages per second; flow-table size on the shared switch; probe success.
Governance overhead is B3 and B4 against B1 (and B1 against B0 for the cost
of mutation itself).

  sudo python3 experiments/cost_e14_steady_state.py [--runs 5 --duration 1200]

The plan asked for 10 one-hour runs per configuration (50 h). The defaults
here (5 x 20 min, about 9 h with start-up) keep the t-intervals; raise them
if the machine is free.

Replica state is sampled every --state-sample s (0 turns it off), as in E19,
so misdelivery can be split by whether the probed host's vIP was held by
another host at that moment. That measures, rather than infers, how much of
the misdelivery under B0 to B2 comes from duplicate addresses.
"""

import argparse
import bisect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import Checkpoint, counter_delta, t_interval, write_result  # noqa: E402
from cost_testbed import TestbedRun  # noqa: E402

ROLES = ("replicas", "dead", "ovs", "dns")


def split_by_state(state, probe):
    """
    Misdelivery against ground truth: was the probed vIP held by two hosts
    when probed? Percentages are of answered probes, unlike probe_misdelivered.
    """
    times = [s["ts"] for s in state]
    ok = [p for p in probe if p.get("ok")]
    mis = in_dup = mis_in = 0
    ok = [p for p in ok if bisect.bisect_right(times, p["ts"]) > 0]   # skip probes before the first sample
    for p in ok:
        dup = state[bisect.bisect_right(times, p["ts"]) - 1]["dup"]
        bad = p.get("served_by") != "h" + p["host"].split("-")[1]
        hit = p.get("vip") in dup
        mis += bad
        in_dup += hit
        mis_in += bad and hit
    out_dup = len(ok) - in_dup
    return dict(state_samples=len(state),
                collision_pct=100 * sum(1 for s in state if s["dup"]) / len(state),
                dup_vips_mean=sum(len(s["dup"]) for s in state) / len(state),
                unserved_pct=100 * sum(s["unserved"] for s in state) / max(1, sum(s["total"] for s in state)),
                probes_to_dup_pct=100 * in_dup / len(ok) if ok else None,
                misdelivered_explained_pct=100 * mis_in / mis if mis else None,
                misdelivery_to_dup_pct=100 * mis_in / in_dup if in_dup else None,
                misdelivery_outside_dup_pct=100 * (mis - mis_in) / out_dup if out_dup else None)


def one_run(config, k, m, interval_s, duration_s, raw, tag, probe_rate, state_sample_s):
    with TestbedRun(config, k=k, m=m, interval_s=interval_s, raw_dir=raw, tag=tag,
                    state_sample_s=state_sample_s or None) as run:
        run.start_probe(rate=probe_rate)
        h0 = sum(run.tb.health(r).get("mutations", 0) for r in range(k))
        t0, t1 = run.measure(duration_s)
        h1 = sum(run.tb.health(r).get("mutations", 0) for r in range(k))
    d = run.collect()
    w = t1 - t0
    c = counter_delta(d["all_cost"], t0, t1)
    probe = d["probe"]
    out = dict(config=config, window_s=w, mutations_per_s=(h1 - h0) / w,
               dead_rps=sum(v for k_, v in c.items() if k_.startswith("dead:")) / w,
               of_tx_per_s=sum(v for k_, v in c.items() if k_.startswith("of_tx:")) / w,
               packet_in_per_s=c.get("of_rx:PacketIn", 0) / w,
               flows_mean=(sum(f["core"] for f in d["flows"]) / len(d["flows"])) if d["flows"] else None,
               flows_max=max((f["core"] for f in d["flows"]), default=None),
               probe_ok=(sum(1 for p in probe if p.get("ok")) / len(probe)) if probe else None,
               # ok counts an answer from any backend; S2 shows up here, not in probe_ok
               probe_misdelivered=(sum(1 for p in probe if p.get("ok") and p.get("served_by")
                                       != "h" + p["host"].split("-")[1]) / len(probe)) if probe else None,
               counters=c, resources=d["resources"])
    if d["state"]:
        out.update(split_by_state(d["state"], probe))
    for role in ROLES:
        r = d["resources"].get(role)
        if r:
            out[f"{role}_cpu_core_s_per_h"] = r["cpu_core_s_per_h"]
            out[f"{role}_rss_mb"] = r["rss_mb_mean"]
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--configs", default="B0,B1,B2,B3,B4")
    p.add_argument("--k", type=int, default=5)
    p.add_argument("--m", type=int, default=8)
    p.add_argument("--interval", type=float, default=30)
    p.add_argument("--runs", type=int, default=5)
    p.add_argument("--duration", type=float, default=1200)
    p.add_argument("--probe-rate", type=float, default=0.2, help="requests/s per host")
    p.add_argument("--state-sample", type=float, default=0.5, help="replica state period, s (0: off)")
    args = p.parse_args()
    ck = Checkpoint("e14", args)
    configs = args.configs.split(",")
    # Configurations interleave by round, so a stop between sittings falls between rounds.
    res = {}
    for i in range(args.runs):
        for config in configs:
            tag = f"{config}_{i}"
            res[tag] = ck.run(tag, lambda: one_run(config, args.k, args.m, args.interval, args.duration,
                                                   ck.raw, tag, args.probe_rate, args.state_sample),
                               args.duration + 150)
    cells = []
    for config in configs:
        runs = [res[f"{config}_{i}"] for i in range(args.runs)]
        cell = dict(config=config, runs=runs)
        keys = ["mutations_per_s", "dead_rps", "of_tx_per_s", "packet_in_per_s", "flows_mean",
                "flows_max", "probe_ok", "probe_misdelivered", "collision_pct", "dup_vips_mean", "unserved_pct",
                "probes_to_dup_pct", "misdelivered_explained_pct", "misdelivery_to_dup_pct",
                "misdelivery_outside_dup_pct"] + [f"{r}_{x}" for r in ROLES for x in ("cpu_core_s_per_h", "rss_mb")]
        for key in keys:
            cell[key] = t_interval([r.get(key) for r in runs])
        cells.append(cell)
        print(f"{config}: controllers {cell['replicas_cpu_core_s_per_h']['mean'] or 0:.1f} core-s/h, "
              f"DEAD {cell['dead_cpu_core_s_per_h']['mean'] or 0:.1f} core-s/h, "
              f"{cell['dead_rps']['mean'] or 0:.2f} DEAD req/s, flows {cell['flows_mean']['mean'] or 0:.0f}")
    base = {c["config"]: c for c in cells}
    overhead = {}
    if "B1" in base:
        b1 = base["B1"]["replicas_cpu_core_s_per_h"]["mean"]
        for name in ("B2", "B3", "B4"):
            if name in base and b1:
                overhead[name] = base[name]["replicas_cpu_core_s_per_h"]["mean"] - b1
    ck.finish(write_result("e14_steady_state", dict(k=args.k, m=args.m, interval_s=args.interval, runs=args.runs,
                                          state_sample_s=args.state_sample,
                                          duration_s=args.duration, cells=cells,
                                          controller_overhead_core_s_per_h_vs_B1=overhead, raw_dir=ck.raw,
                                          checkpoint=ck.meta())))


if __name__ == "__main__":
    main()
