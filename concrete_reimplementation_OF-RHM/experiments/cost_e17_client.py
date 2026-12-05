#!/usr/bin/env python3
"""
E17: data-plane and client cost, k = 5, m = 8, B0 to B4.

Client workload from the client namespace, all at once:
  - short requests, resolving before every request (1/s per host): packet-ins
    and flow installs per mutation, first-request latency to a new vIP
    against steady state;
  - short requests with DNS caching for the TTL (= I) (1/s per host): the
    failures a caching client sees after a mutation, and resolutions per
    client-host pair per hour;
  - long-lived TCP echo flows to --long-hosts hosts: disruptions per hour and
    outage length (what established sessions see, FB-O8).
DNS server CPU per thousand resolutions from the resource sampler.

  sudo python3 experiments/cost_e17_client.py [--runs 5 --duration 900]
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import PROJECT_DIR, Checkpoint, counter_delta, pctl, read_jsonl, t_interval, write_result  # noqa: E402
from cost_testbed import TestbedRun  # noqa: E402

SLOW_FIRST_MS = 500


def analyse_always(probe):
    """
    First request to a new vIP against steady-state requests. first_slow counts
    first attempts that failed or took over 500 ms: a lost first SYN costs a
    1 s retransmission, which the prober's 1 s timeout reports as a failure.
    """
    last = {}
    first, steady = [], []
    first_attempts = first_slow = 0
    for p in sorted(probe, key=lambda r: r["ts"]):
        prev, vip = last.get(p["host"]), p.get("vip")
        if vip is not None and prev is not None and vip != prev:
            first_attempts += 1
            first_slow += (not p.get("ok")) or p.get("latency_ms", 0) > SLOW_FIRST_MS
        if not p.get("ok") or p.get("vip") is None:
            last[p["host"]] = p.get("vip")
            continue
        prev = last.get(p["host"])
        (first if prev is not None and prev != p["vip"] else steady).append(p["latency_ms"])
        last[p["host"]] = p["vip"]
    return dict(first_ms_median=pctl(first, 50), first_ms_p99=pctl(first, 99), first_n=len(first),
                first_attempts=first_attempts, first_slow=first_slow,
                steady_ms_median=pctl(steady, 50), steady_ms_p99=pctl(steady, 99),
                fail_frac=sum(1 for p in probe if not p.get("ok")) / len(probe) if probe else None,
                misdelivered=sum(1 for p in probe if p.get("ok") and p.get("served_by")
                                 != "h" + p["host"].split("-")[1]))


def analyse_ttl(probe, window_s, hosts):
    fresh = sum(1 for p in probe if p.get("fresh"))
    return dict(fail_frac=sum(1 for p in probe if not p.get("ok")) / len(probe) if probe else None,
                resolutions_per_host_hour=fresh / hosts / window_s * 3600 if hosts else None)


def analyse_long(flows, window_s, hosts):
    dis = [f for f in flows if f["event"] == "disrupted"]
    rec = [f["outage_s"] for f in flows if f["event"] in ("recovered", "end_down")]
    return dict(disruptions_per_host_hour=len(dis) / hosts / window_s * 3600 if hosts else None,
                outage_s_median=pctl(rec, 50), outage_s_p99=pctl(rec, 99), outages=len(rec))


def one_run(config, k, m, interval_s, duration_s, raw, tag, long_hosts):
    with TestbedRun(config, k=k, m=m, interval_s=interval_s, raw_dir=raw, tag=tag) as run:
        names = run.host_names()
        run.start_probe(rate=1.0, resolve="always")
        ttl_path = os.path.join(raw, f"{tag}_probe_ttl.jsonl")
        run.start_probe(rate=1.0, resolve="ttl", out=ttl_path)
        long_path = os.path.join(raw, f"{tag}_long.jsonl")
        lh = ",".join(names[:long_hosts])
        run.tb.client.cmd(f"cd {PROJECT_DIR} && python3 experiments/cost_longflow.py --hosts {lh} "
                          f"--duration {duration_s + 60} --out {long_path} > /dev/null 2>&1 &")
        h0 = sum(run.tb.health(r).get("mutations", 0) for r in range(k))
        t0, t1 = run.measure(duration_s)
        h1 = sum(run.tb.health(r).get("mutations", 0) for r in range(k))
        run.tb.client.cmd("pkill -f cost_longflow.py")
    d = run.collect()
    w, muts = t1 - t0, max(1, h1 - h0)
    c = counter_delta(d["all_cost"], t0, t1)
    ttl = [p for p in read_jsonl(ttl_path) if t0 <= p["ts"] <= t1]
    longf = [f for f in read_jsonl(long_path) if t0 <= f["ts"] <= t1]
    flows = d["flows"]
    churn = sum(abs(b["core"] - a["core"]) for a, b in zip(flows, flows[1:])) / w if len(flows) > 1 else None
    dns = d["resources"].get("dns", {})
    resolves = sum(1 for p in d["probe"] if p.get("fresh")) + sum(1 for p in ttl if p.get("fresh"))
    return dict(config=config, mutations=h1 - h0, window_s=w,
                packet_in_per_mut=c.get("of_rx:PacketIn", 0) / muts,
                flow_install_per_mut=c.get("flow_install", 0) / muts,
                of_tx_per_mut=sum(v for n, v in c.items() if n.startswith("of_tx:")) / muts,
                flow_churn_per_s=churn,
                always=analyse_always(d["probe"]),
                ttl=analyse_ttl(ttl, w, len(names)),
                long=analyse_long(longf, w, long_hosts),
                dns_cpu_ms_per_1000=(dns.get("cpu_core_s", 0) / resolves * 1e6) if resolves else None)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--configs", default="B0,B1,B2,B3,B4")
    p.add_argument("--k", type=int, default=5)
    p.add_argument("--m", type=int, default=8)
    p.add_argument("--interval", type=float, default=30)
    p.add_argument("--runs", type=int, default=5)
    p.add_argument("--duration", type=float, default=900)
    p.add_argument("--long-hosts", type=int, default=8)
    args = p.parse_args()
    ck = Checkpoint("e17", args)
    configs = args.configs.split(",")
    # Configurations interleave by round, so a stop between sittings falls between rounds.
    res = {}
    for i in range(args.runs):
        for config in configs:
            tag = f"{config}_{i}"
            res[tag] = ck.run(tag, lambda: one_run(config, args.k, args.m, args.interval, args.duration,
                                                   ck.raw, tag, args.long_hosts), args.duration + 150)
    cells = []
    for config in configs:
        runs = [res[f"{config}_{i}"] for i in range(args.runs)]
        flat = lambda key, sub=None: t_interval([(r[sub][key] if sub else r[key]) for r in runs])
        cell = dict(config=config, runs=runs,
                    packet_in_per_mut=flat("packet_in_per_mut"), flow_install_per_mut=flat("flow_install_per_mut"),
                    flow_churn_per_s=flat("flow_churn_per_s"),
                    first_ms_median=flat("first_ms_median", "always"), steady_ms_median=flat("steady_ms_median", "always"),
                    first_attempts=sum(r["always"]["first_attempts"] for r in runs),
                    first_slow=sum(r["always"]["first_slow"] for r in runs),
                    always_fail=flat("fail_frac", "always"), ttl_fail=flat("fail_frac", "ttl"),
                    resolutions_per_host_hour=flat("resolutions_per_host_hour", "ttl"),
                    disruptions_per_host_hour=flat("disruptions_per_host_hour", "long"),
                    outage_s_median=flat("outage_s_median", "long"),
                    dns_cpu_ms_per_1000=flat("dns_cpu_ms_per_1000"))
        cells.append(cell)
        print(f"{config}: first-request {cell['first_ms_median']['mean']} ms "
              f"({cell['first_slow']}/{cell['first_attempts']} slow or failed) vs steady "
              f"{cell['steady_ms_median']['mean']} ms; TTL-cache failures {cell['ttl_fail']['mean']}; "
              f"long-flow disruptions/host-h {cell['disruptions_per_host_hour']['mean']}")
    ck.finish(write_result("e17_client", dict(k=args.k, m=args.m, interval_s=args.interval, runs=args.runs,
                                              duration_s=args.duration, cells=cells, raw_dir=ck.raw,
                                              checkpoint=ck.meta())))


if __name__ == "__main__":
    main()
