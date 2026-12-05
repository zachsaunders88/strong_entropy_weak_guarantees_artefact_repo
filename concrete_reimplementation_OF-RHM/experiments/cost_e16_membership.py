#!/usr/bin/env python3
"""
E16: cold start and membership churn on the testbed.

Part A, cold start (k = 1, m = 8), for B2, B3 and B4: time from launching
the controller to (i) its init finishing (the app's `ready` record),
(ii) every host placed, (iii) both switches connected, (iv) the first
mutation; DEAD calls made during start-up; bytes of one W = 120 key batch.

Part B, churn (B4, leased lanes, L = k + 2 lanes, I = 30 s): three replicas
run, then in order
  join     a fourth replica starts
  leave    replica 1 leaves cleanly (POST /leave)
  crash    replica 2 is killed (SIGKILL)
  restart  replica 2's controller starts again
For each event: time until the affected replica serves all its hosts (or
until its hosts are withdrawn), lease calls, flow-table change, and failed
client probes in the 2 I after the event.

  sudo python3 experiments/cost_e16_membership.py [--runs 5]
"""

import argparse
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import (Checkpoint, config_env, counter_delta, dead_env, read_jsonl,  # noqa: E402
                         t_interval, write_result)
from cost_testbed import TestbedRun  # noqa: E402
from topology.ofrhm_multi_topo import DEAD_IP, DEAD_PORT, Testbed  # noqa: E402


def wait_until(pred, timeout_s, step=0.1):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            if pred():
                return time.time()
        except Exception:
            pass
        time.sleep(step)
    return None


def all_placed(tb, r):
    return all(h.get("current_vip") for h in tb.state(r)["hosts"].values())


def none_placed(tb, r):
    return not any(h.get("current_vip") for h in tb.state(r)["hosts"].values())


def cold_start(config, interval_s, raw, i, m=8):
    tb = Testbed(k=1, m=m).build()
    cost = os.path.join(raw, f"cold_{config}_{i}_r{{r}}.jsonl")
    try:
        tb.start_dead(dead_env(interval_s))
        tb.start_backends()
        tb.start_dns()
        env = config_env(config, interval_s, 1)
        env.update(OFRHM_COSTMETER=cost, OFRHM_COSTMETER_EVERY=1)
        t_launch = time.time()
        tb.start_replica(0, env)
        t_up = wait_until(lambda: tb.state(0) is not None, 60)
        t_placed = wait_until(lambda: all_placed(tb, 0), 120)
        tb.wait_connected(60)
        # Connected when the controller has had switch features from both of
        # its switches (the app's `switch` records). OVSDB's is_connected, which
        # wait_connected polls, lags the real connection by several seconds.
        recs = read_jsonl(cost.format(r=0))
        first_seen = {}
        for r in recs:
            if r.get("type") == "switch":
                first_seen.setdefault(r["dpid"], r["ts"])
        t_conn = max(first_seen.values()) if len(first_seen) >= 2 else time.time()
        wait_until(lambda: any(r.get("type") == "mutation" and r.get("ok")
                               for r in read_jsonl(cost.format(r=0))), 3 * interval_s, step=0.5)
        recs = read_jsonl(cost.format(r=0))
        ready = next((r for r in recs if r.get("type") == "ready"), {})
        first = next((r["ts"] for r in recs if r.get("type") == "mutation" and r.get("ok")), None)
        with urllib.request.urlopen(f"http://{DEAD_IP}:{DEAD_PORT}/epoch_key?scope=cold", timeout=2) as resp:
            import json
            e = json.load(resp)["epoch"]
        with urllib.request.urlopen(f"http://{DEAD_IP}:{DEAD_PORT}/epoch_keys?scope=cold&start={e - 119}&end={e}",
                                    timeout=2) as resp:
            batch_bytes = len(resp.read())
        dead_calls = {k: v for k, v in ready.get("counters", {}).items() if k.startswith("dead:")}
        return dict(config=config, init_s=ready.get("startup_s"),
                    process_to_ready_s=(ready["ts"] - t_launch) if ready else None,
                    to_http_s=(t_up - t_launch) if t_up else None,
                    to_placed_s=(t_placed - t_launch) if t_placed else None,
                    to_connected_s=t_conn - t_launch,
                    to_first_mutation_s=(first - t_launch) if first else None,
                    startup_dead_calls=dead_calls, key_batch_bytes=batch_bytes)
    finally:
        tb.stop()


def churn(interval_s, raw, i, m=8):
    k_total = 4                         # three run from the start, the fourth joins
    lanes = k_total + 1
    env = dict(OFRHM_FLEET_SIZE=lanes)
    with TestbedRun("B4", k=k_total, m=m, interval_s=interval_s, raw_dir=raw, tag=f"churn_{i}",
                    lanes=lanes, extra_env=env, warmup_s=0) as run:
        tb = run.tb
        # TestbedRun started all k_total replicas; stop the fourth so it can join.
        tb.post(3, "/leave")
        tb.kill_replica(3, "KILL")
        time.sleep(2 * interval_s)
        run.start_probe(rate=1.0)
        events = []

        def event(name, r, done_pred, timeout):
            t0 = time.time()
            f0 = tb.flow_count("s101")
            run.event(name, replica=r)
            if name == "join" or name == "restart":
                tb.start_replica(r, dict(config_env("B4", interval_s, lanes), **env,
                                         OFRHM_COSTMETER=run.paths["cost"]))
            elif name == "leave":
                tb.post(r, "/leave")
            elif name == "crash":
                tb.kill_replica(r, "KILL")
            t_done = wait_until(done_pred, timeout, step=0.2)
            time.sleep(2 * interval_s)
            t1 = time.time()
            probe = [p for p in read_jsonl(run.paths["probe"]) if t0 <= p["ts"] <= t1
                     and p["host"] in {f"host-{r * m + j + 1}" for j in range(m)}]
            c = counter_delta(run.cost_records(), t0 - 6, t1)
            events.append(dict(event=name, replica=r, time_to_done_s=(t_done - t0) if t_done else None,
                               flows_delta=tb.flow_count("s101") - f0,
                               lease_calls={n: v for n, v in c.items() if "lane_lease" in n},
                               probes=len(probe), probe_failed=sum(1 for p in probe if not p.get("ok"))))
            print(f"  churn {i} {name} r{r}: done in {events[-1]['time_to_done_s']}, "
                  f"{events[-1]['probe_failed']}/{events[-1]['probes']} probes failed")

        event("join", 3, lambda: all_placed(tb, 3), 4 * interval_s + 120)
        event("leave", 1, lambda: none_placed(tb, 1), 30)
        # Crash: done is the state file showing nothing (the process is gone); the
        # cost is what clients see until the lease lapses and rules time out.
        event("crash", 2, lambda: False, 1)
        event("restart", 2, lambda: all_placed(tb, 2), 4 * interval_s + 200)
    return events


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--runs", type=int, default=5)
    p.add_argument("--interval", type=float, default=30)
    p.add_argument("--configs", default="B2,B3,B4")
    p.add_argument("--skip-churn", action="store_true")
    args = p.parse_args()
    ck = Checkpoint("e16", args)
    configs = args.configs.split(",")
    # Configurations interleave by round, so a stop between sittings falls between rounds.
    res = {}
    for i in range(args.runs):
        for config in configs:
            tag = f"cold_{config}_{i}"
            res[tag] = ck.run(tag, lambda: cold_start(config, args.interval, ck.raw, i),
                              3 * args.interval + 150, kind="cold")
    cold = []
    for config in configs:
        runs = [res[f"cold_{config}_{i}"] for i in range(args.runs)]
        cell = dict(config=config, runs=runs)
        for key in ("init_s", "process_to_ready_s", "to_placed_s", "to_connected_s",
                    "to_first_mutation_s", "key_batch_bytes"):
            cell[key] = t_interval([r.get(key) for r in runs])
        cold.append(cell)
        print(f"cold {config}: placed after {cell['to_placed_s']['mean'] or 0:.2f} s, "
              f"init {cell['init_s']['mean'] or 0:.2f} s")
    churn_runs = [] if args.skip_churn else [
        ck.run(f"churn_{i}", lambda: churn(args.interval, ck.raw, i), 18 * args.interval + 400, kind="churn")
        for i in range(args.runs)]
    summary = {}
    for name in ("join", "leave", "crash", "restart"):
        evs = [e for run in churn_runs for e in run if e["event"] == name]
        summary[name] = dict(time_to_done_s=t_interval([e["time_to_done_s"] for e in evs]),
                             probe_fail_frac=t_interval([e["probe_failed"] / e["probes"] if e["probes"] else None
                                                         for e in evs]),
                             flows_delta=t_interval([e["flows_delta"] for e in evs]))
    ck.finish(write_result("e16_membership", dict(interval_s=args.interval, runs=args.runs, cold_start=cold,
                                                  churn=churn_runs, churn_summary=summary, raw_dir=ck.raw,
                                                  checkpoint=ck.meta())))


if __name__ == "__main__":
    main()
