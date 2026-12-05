#!/usr/bin/env python3
"""
E15 parts 2 and 3: DEAD v2.0 capacity, and scale-out of key service.

An open-loop load generator replays the request mix of a leased-lane (B4)
fleet of H hosts (m per replica, interval I) against DEAD, for increasing H,
until DEAD no longer keeps up. Latency is measured from each request's
scheduled send time, so a saturated server shows up as latency, not as a
slower generator (no coordinated omission).

The mix per host mutation and per replica second comes from E13's counters
(--mix mix.json, written by cost_e13_mutation_breakdown.py); without it the
default is read off the v2.0 code (see DEFAULT_MIX).

Knee: the largest H at which achieved >= 95% of offered, p99 < --p99-limit-ms
(one poll gap, 1 s) and errors < 0.1%. Hosts served per DEAD instance at I.

  python3 experiments/cost_e15_capacity.py --pin-dead 2 --pin-gen 4-7
  python3 experiments/cost_e15_capacity.py --instances 2 --pin-dead 2,3   # part 3
"""

import argparse
import json
import math
import multiprocessing as mp
import os
import queue
import random
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import new_secret, pctl, t_interval, write_result  # noqa: E402
from cost_e12_dead_endpoints import cpu_seconds, start_local_dead  # noqa: E402

# Requests per host mutation, and per replica per second, under B4 (leased
# lanes, per-host firing). From controller/mutation.py and vip_allocator.py:
# each deadline draws J from DEAD (fire:<host>) and each lane pick draws an
# index; each replica's wake cap is a DEAD draw every U[0.5, 1] s (1.33/s);
# keys are fetched once per epoch; leases renew every TTL/3 (30 s).
DEFAULT_MIX = dict(
    per_mutation={"entropy_int": 2.0},
    per_replica_per_s={"entropy_int": 1 / 0.75, "epoch_keys": None, "lease_renew": 1 / 30.0},
)


def rates_for(hosts, m, interval_s, mix, jitter_frac=0.25):
    """Requests per second by endpoint for a fleet of `hosts` hosts."""
    replicas = math.ceil(hosts / m)
    mut_rate = hosts / (interval_s * (1 + jitter_frac / 2))
    rates = {}
    for ep, n in mix["per_mutation"].items():
        rates[ep] = rates.get(ep, 0.0) + n * mut_rate
    for ep, r in mix["per_replica_per_s"].items():
        r = 1.0 / interval_s if r is None else r          # epoch_keys: once per epoch (= I)
        rates[ep] = rates.get(ep, 0.0) + r * replicas
    return rates, replicas, mut_rate


# ---------------------------------------------------------------------------
# generator worker process
# ---------------------------------------------------------------------------

def _worker(urls, rates, duration_s, threads, epoch_len, leases_n, seed, out_q):
    import requests
    rnd = random.Random(seed)
    total = sum(rates.values())
    eps = list(rates)
    weights = [rates[e] for e in eps]
    sched = queue.Queue()
    results = []
    lock = threading.Lock()
    leases = []
    lease_url = urls[0]                      # one lease authority per scope
    s0 = requests.Session()
    for i in range(leases_n):
        sc = f"lg-{os.getpid()}-{i}"
        g = s0.post(f"{lease_url}/lane_lease", params=dict(scope=sc, lanes=8), timeout=5).json()
        leases.append(dict(scope=sc, lane=g["lane"], token=g["token"], counter=0, lock=threading.Lock()))
    rr = [0]

    def call(s, ep):
        if ep == "entropy_int":
            u = urls[rr[0] % len(urls)]
            rr[0] += 1
            return s.get(f"{u}/entropy_int", params=dict(bits=64, context="fire:lg"), timeout=5)
        if ep == "epoch_keys":
            u = urls[rr[0] % len(urls)]
            rr[0] += 1
            e = int(time.time() // epoch_len)
            return s.get(f"{u}/epoch_keys", params=dict(scope="lg", start=e, end=e), timeout=5)
        if ep == "lease_renew":
            le = leases[rnd.randrange(len(leases))]
            with le["lock"]:
                le["counter"] += 1
                c = le["counter"]
            return s.post(f"{lease_url}/lane_lease/renew",
                          params=dict(scope=le["scope"], lane=le["lane"], token=le["token"], counter=c),
                          timeout=5)
        raise ValueError(ep)

    def run_thread():
        s = requests.Session()
        local = []
        while True:
            item = sched.get()
            if item is None:
                break
            t_sched, ep = item
            ok = False
            try:
                r = call(s, ep)
                ok = r.status_code < 400
            except Exception:
                pass
            local.append((t_sched, time.time() - t_sched, ok, ep))
        with lock:
            results.extend(local)

    pool = [threading.Thread(target=run_thread, daemon=True) for _ in range(threads)]
    for t in pool:
        t.start()
    t_start = time.time() + 0.5
    t = t_start
    end = t_start + duration_s
    sent = 0
    while t < end:
        t += rnd.expovariate(total)
        now = time.time()
        if t > now:
            time.sleep(t - now)
        sched.put((t, rnd.choices(eps, weights)[0]))
        sent += 1
    for _ in pool:
        sched.put(None)
    for th in pool:
        th.join(timeout=30)
    out_q.put(dict(sent=sent, results=results, t_start=t_start, t_end=end))


def run_step(urls, rates, duration_s, procs, threads, epoch_len, leases_per_proc):
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    per = {e: r / procs for e, r in rates.items()}
    ps = [ctx.Process(target=_worker, args=(urls, per, duration_s, threads, epoch_len,
                                             leases_per_proc, i * 7919 + int(time.time()), q))
          for i in range(procs)]
    for p in ps:
        p.start()
    outs = [q.get(timeout=duration_s + 120) for _ in ps]
    for p in ps:
        p.join(timeout=10)
    res = [r for o in outs for r in o["results"]]
    lat = [r[1] * 1000 for r in res]
    offered = sum(rates.values())
    done = len(res)
    ok = sum(1 for r in res if r[2])
    t_end = max(o["t_end"] for o in outs)
    in_window = sum(1 for r in res if r[0] + r[1] <= t_end)
    return dict(offered_rps=offered, achieved_rps=in_window / duration_s, sent=sum(o["sent"] for o in outs),
                completed=done, errors=done - ok, error_rate=(done - ok) / done if done else 1.0,
                p50_ms=pctl(lat, 50), p99_ms=pctl(lat, 99), max_ms=max(lat) if lat else None)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--hosts", default="100,250,500,1000,2000,4000,8000,16000,32000")
    p.add_argument("--m", type=int, default=8, help="hosts per replica")
    p.add_argument("--interval", type=float, default=30.0)
    p.add_argument("--mix", default=None, help="JSON mix from E13")
    p.add_argument("--instances", type=int, default=1, help="DEAD instances sharing one secret")
    p.add_argument("--urls", default=None, help="use running DEAD instances instead (comma list)")
    p.add_argument("--step-s", type=float, default=30)
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--procs", type=int, default=4)
    p.add_argument("--threads", type=int, default=64, help="per generator process")
    p.add_argument("--pin-dead", default=None, help="CPU list per instance, ';' between instances")
    p.add_argument("--pin-gen", default=None, help="taskset CPU list for this generator")
    p.add_argument("--p99-limit-ms", type=float, default=1000)
    p.add_argument("--stop-after-fail", type=int, default=2)
    p.add_argument("--refine", type=int, default=4, help="bisection steps around the knee")
    args = p.parse_args()

    if args.pin_gen and hasattr(os, "sched_setaffinity"):
        cpus = set()
        for part in args.pin_gen.split(","):
            a, _, b = part.partition("-")
            cpus.update(range(int(a), int(b or a) + 1))
        os.sched_setaffinity(0, cpus)

    mix = DEFAULT_MIX
    if args.mix:
        with open(args.mix) as f:
            mix = json.load(f)

    procs_dead, pids = [], []
    if args.urls:
        urls = args.urls.split(",")
    else:
        secret = new_secret()
        pins = (args.pin_dead or "").split(";") if args.pin_dead else [None] * args.instances
        urls = []
        for i in range(args.instances):
            port = 8030 + i
            pr = start_local_dead(port, pins[i] if i < len(pins) else None,
                                  dict(DEAD_EPOCH_SECRET=secret, DEAD_EPOCH_LENGTH_S=str(args.interval),
                                       DEAD_LEASE_FRESH="1"))
            procs_dead.append(pr)
            pids.append(pr.pid)
            urls.append(f"http://127.0.0.1:{port}")

    def measure(H):
        rates, replicas, mut_rate = rates_for(H, args.m, args.interval, mix)
        leases_per_proc = max(1, math.ceil(replicas / args.procs))
        runs = []
        for _ in range(args.runs):
            cpu0 = [cpu_seconds(pid) for pid in pids]
            res = run_step(urls, rates, args.step_s, args.procs, args.threads, args.interval,
                           leases_per_proc)
            cpu1 = [cpu_seconds(pid) for pid in pids]
            if pids and None not in cpu0 + cpu1:
                res["dead_cpu_cores"] = [(b - a) / args.step_s for a, b in zip(cpu0, cpu1)]
            runs.append(res)
        ok = [r["achieved_rps"] >= 0.95 * r["offered_rps"] and r["p99_ms"] is not None
              and r["p99_ms"] < args.p99_limit_ms and r["error_rate"] < 0.001 for r in runs]
        step = dict(hosts=H, replicas=replicas, mutations_per_s=mut_rate, offered=rates,
                    sustained=all(ok), runs=runs,
                    p99_ms=t_interval([r["p99_ms"] for r in runs]),
                    p50_ms=t_interval([r["p50_ms"] for r in runs]),
                    achieved_rps=t_interval([r["achieved_rps"] for r in runs]))
        print(f"H={H:6d} ({replicas} replicas, {mut_rate:.1f} mut/s, {sum(rates.values()):.0f} req/s): "
              f"achieved {step['achieved_rps']['mean']:.0f} req/s, p50 {step['p50_ms']['mean']:.1f} ms, "
              f"p99 {step['p99_ms']['mean']:.1f} ms -> {'ok' if step['sustained'] else 'NOT sustained'}")
        return step

    steps = []
    fails = 0
    try:
        for H in [int(h) for h in args.hosts.split(",")]:
            steps.append(measure(H))
            fails = 0 if steps[-1]["sustained"] else fails + 1
            if fails >= args.stop_after_fail:
                break
        # Bisect between the largest sustained H and the smallest failing one above it.
        for _ in range(args.refine):
            good_h = [s["hosts"] for s in steps if s["sustained"]]
            bad_h = [s["hosts"] for s in steps if not s["sustained"] and (not good_h or s["hosts"] > max(good_h))]
            if not good_h or not bad_h:
                break
            lo, hi = max(good_h), min(bad_h)
            if hi - lo <= max(1, lo // 20):
                break
            steps.append(measure((lo + hi) // 2))
    finally:
        for pr in procs_dead:
            pr.terminate()
            pr.wait(timeout=5)

    good = [s for s in steps if s["sustained"]]
    knee = max(good, key=lambda s: s["hosts"]) if good else None
    if knee:
        print(f"\nKnee: {knee['hosts']} hosts at I={args.interval:g} s, m={args.m} "
              f"({knee['mutations_per_s']:.0f} mutations/s) on {len(urls)} DEAD instance(s)")
    write_result(f"e15_capacity_{len(urls)}inst",
                 dict(instances=len(urls), m=args.m, interval_s=args.interval, mix=mix,
                      step_s=args.step_s, runs=args.runs, procs=args.procs, threads=args.threads,
                      pin_dead=args.pin_dead, pin_gen=args.pin_gen, steps=steps,
                      knee_hosts=knee["hosts"] if knee else None,
                      knee_mutations_per_s=knee["mutations_per_s"] if knee else None))



if __name__ == "__main__":
    main()
