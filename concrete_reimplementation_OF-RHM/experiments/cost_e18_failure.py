#!/usr/bin/env python3
"""
E18: failure-path cost end to end (the network-layer counterpart of E7's
outage rows and E8's signal latency), k = 5, m = 8.

Scenarios, each held for --hold intervals and then cleared:
  one_drop   DEAD unreachable for replica 0 only (iptables on the DEAD host)
  all_drop   DEAD unreachable for every replica
  degraded   200 ms added latency and 10% loss on DEAD's link (netem)
  restart    DEAD killed and restarted after 5 s with the same secret
             (key service survives; the lease table does not, see leases.py)

Per scenario and run: time from the fault to /health leaving healthy (signal)
and to the first withdrawal on an affected replica; host-time unserved, over
the affected replicas' hosts and over the fleet, and any address held twice
(state sampled every 0.5 s); client probes to affected hosts that failed;
failed mutation attempts (a retry count: B4 fails instantly with no lane and
retries every wake, B3 blocks on DEAD, so it does not compare across configs);
time after clearing (restart: after DEAD is back) until every affected replica
is healthy with all hosts placed, a sub-second dip to m - 1 while healthy
being a mutation in flight, not a failure.

Metrics are computed from the run's raw files, so --recompute rebuilds a
summary from earlier raw folders. Given several, each cell is taken from the
last folder that has it, which merges a partial rerun into the full campaign.

  sudo python3 experiments/cost_e18_failure.py [--runs 10 --interval 10]
  python3 experiments/cost_e18_failure.py --recompute results/v2_cost/raw/e18_A results/v2_cost/raw/e18_B

I = 10 s by default so 20 intervals take 200 s; --interval 30 for the
deployed setting.
"""

import argparse
import glob
import json
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import RESULTS_DIR, Checkpoint, read_jsonl, t_interval, write_result  # noqa: E402

SCENARIOS = ("one_drop", "all_drop", "degraded", "restart")
CELL_KEYS = ("signal_s", "withdraw_s", "unserved_frac_affected", "unserved_frac", "probe_fail_frac",
             "failed_mutations", "recovery_s", "dup_samples")
# A healthy replica with one host unplaced for less than this is mid-mutation:
# 44 such dips before any fault in the 2026-11 campaign, median 0.21 s, max 0.82 s.
DIP_S = 1.0


class HealthWatch:
    def __init__(self, tb, replicas, path):
        self.tb, self.replicas, self.path = tb, replicas, path
        self.stop = threading.Event()
        self.log = []
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        last = {}
        with open(self.path, "a") as f:
            while not self.stop.is_set():
                for r in self.replicas:
                    try:
                        h = self.tb.health(r)
                        st = h.get("status")
                        placed = sum(1 for x in self.tb.state(r)["hosts"].values() if x.get("current_vip"))
                    except Exception:
                        st, placed = "unreachable", None
                    rec = dict(ts=time.time(), replica=r, status=st, placed=placed)
                    self.log.append(rec)
                    if last.get(r) != (st, placed):
                        f.write(json.dumps(rec) + "\n")
                        f.flush()
                        last[r] = (st, placed)
                self.stop.wait(0.2)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=5)

    def first(self, t0, pred, replicas):
        return first_after(self.log, t0, pred, replicas)

    def recovered(self, t_clear, replicas, m, t_end=None):
        return recovered(self.log, t_clear, replicas, m, t_end)


def first_after(log, t0, pred, replicas):
    hits = [x["ts"] for x in log if x["ts"] >= t0 and x["replica"] in replicas and pred(x)]
    return min(hits) - t0 if hits else None


def recovered(log, t_clear, replicas, m, t_end=None, dip_s=DIP_S):
    """
    Earliest time after t_clear from which every replica stays good to t_end.
    `log` is either every sample or only the changes (health.jsonl); a record
    holds until that replica's next one, and the last record before t_clear
    is the state at t_clear.
    """
    t_end = t_end if t_end is not None else max((x["ts"] for x in log), default=t_clear)
    since = []
    for r in replicas:
        xs = sorted((x for x in log if x["replica"] == r), key=lambda x: x["ts"])
        if not xs:
            return None
        good_from = t_clear
        for a, b in zip(xs, xs[1:] + [None]):
            end = b["ts"] if b is not None else t_end
            if end <= t_clear:
                continue
            ok = a["status"] == "healthy" and (a["placed"] == m or (a["placed"] == m - 1 and end - a["ts"] < dip_s))
            if not ok:
                if b is None:
                    return None              # still bad at the end
                good_from = max(good_from, end)
        since.append(good_from)
    return max(since) - t_clear


def metrics(raw, tag, scenario, config, k, m, interval_s):
    """One run's metrics from its raw files."""
    path = lambda kind: os.path.join(raw, f"{tag}_{kind}.jsonl")
    # Raw files are appended to, so a run retried after a crash leaves the
    # failed attempt in front; only what follows the last build counts.
    events = read_jsonl(path("events"))
    builds = [i for i, e in enumerate(events) if e["event"] == "build"]
    events = events[builds[-1]:] if builds else events
    t_build = events[0]["ts"] if events else 0
    ev = {}
    for e in events:
        ev.setdefault(e["event"], e["ts"])
    if "fault" not in ev or "clear" not in ev:
        raise ValueError(f"{tag}: run did not finish (no fault/clear event)")
    t_fault = ev["fault"]
    t_clear = ev.get("dead_restarted", ev["clear"]) if scenario == "restart" else ev["clear"]
    t_end = ev.get("end", ev["clear"] + 4 * interval_s + 20)    # raw folders before 2026-11-03 have no end
    win = lambda r: t_fault <= r["ts"] <= t_end
    affected = [0] if scenario == "one_drop" else list(range(k))
    aff_hosts = {f"host-{r * m + j + 1}" for r in affected for j in range(m)}
    state = [s for s in read_jsonl(path("state")) if win(s)]
    probe = [p for p in read_jsonl(path("probe")) if win(p) and p["host"] in aff_hosts]
    health = [x for x in read_jsonl(path("health")) if x["ts"] >= t_build]
    cost = [r for i in range(k + 4) for r in read_jsonl(path(f"cost_r{i}")) if win(r)]

    def unserved_affected(s):
        if "unserved_hosts" in s:
            return sum(1 for h in s["unserved_hosts"] if h in aff_hosts)
        # Older samples have only the fleet count, which is the affected count
        # when every replica is affected.
        return s["unserved"] if len(affected) == k else None

    withdraws = sorted(r["ts"] for r in cost if r.get("type") == "withdraw" and int(r.get("replica", -1)) in affected)
    mean = lambda xs: sum(xs) / len(xs) if xs else None
    return dict(scenario=scenario, config=config,
                signal_s=first_after(health, t_fault, lambda x: x["status"] != "healthy", affected),
                withdraw_s=(withdraws[0] - t_fault) if withdraws else None,
                unserved_frac=mean([s["unserved"] / s["total"] for s in state if s["total"]]),
                unserved_frac_affected=mean([unserved_affected(s) / len(aff_hosts) for s in state
                                             if s["total"] and unserved_affected(s) is not None]),
                dup_samples=sum(1 for s in state if s["dup"]), samples=len(state),
                probe_fail_frac=mean([0 if p.get("ok") else 1 for p in probe]),
                failed_mutations=sum(1 for r in cost if r.get("type") == "mutation" and not r.get("ok")),
                recovery_s=recovered(health, t_clear, affected, m, t_end))


def one_run(config, scenario, k, m, interval_s, hold, raw, tag):
    from cost_testbed import TestbedRun
    with TestbedRun(config, k=k, m=m, interval_s=interval_s, raw_dir=raw, tag=tag,
                    state_sample_s=0.5) as run:
        tb = run.tb
        run.start_probe(rate=1.0)
        watch = HealthWatch(tb, list(range(k)), os.path.join(raw, f"{tag}_health.jsonl"))
        time.sleep(interval_s)
        run.event("fault", scenario=scenario)
        if scenario == "one_drop":
            tb.impair_dead(replica=0, drop=True)
        elif scenario == "all_drop":
            tb.impair_dead(drop=True)
        elif scenario == "degraded":
            tb.impair_dead(delay_ms=200, loss_pct=10)
        if scenario == "restart":
            run.restart_dead()
            time.sleep(hold * interval_s)
        else:
            time.sleep(hold * interval_s)
            tb.clear_dead()
        run.event("clear")
        time.sleep(4 * interval_s + 20)
        run.event("end")
        watch.close()
    return metrics(raw, tag, scenario, config, k, m, interval_s)


def summarise(res, configs, scenarios, runs):
    cells = []
    for config in configs:
        for scenario in scenarios:
            rs = [res[f"{config}_{scenario}_{i}"] for i in range(runs) if f"{config}_{scenario}_{i}" in res]
            if not rs:
                continue
            cell = dict(config=config, scenario=scenario, runs=rs)
            for key in CELL_KEYS:
                cell[key] = t_interval([r[key] for r in rs])
            cells.append(cell)
            print(f"{config} {scenario}: signal {cell['signal_s']['mean']} s, withdraw {cell['withdraw_s']['mean']} s, "
                  f"unserved (affected) {cell['unserved_frac_affected']['mean']}, "
                  f"recovery {cell['recovery_s']['mean']} s, dup samples {cell['dup_samples']['mean']}")
    return cells


def finished_tags(d):
    """Runs a raw folder's checkpoint records as done (crashed or set-aside runs are not)."""
    name = os.path.basename(os.path.normpath(d))
    tags = set()
    for p in glob.glob(os.path.join(RESULTS_DIR, "raw", "e18_*.ckpt*.json")):
        with open(p) as f:
            ck = json.load(f)
        if ck.get("raw_dir") and os.path.basename(os.path.normpath(ck["raw_dir"])) == name:
            tags |= set(ck["done"])
    return tags


def recompute(dirs, args):
    tag_re = re.compile(r"^(B\d)_(" + "|".join(SCENARIOS) + r")_(\d+)$")
    source, done = {}, {}              # (config, scenario) -> raw folder, last one wins
    for d in dirs:
        done[d] = finished_tags(d)
        if not done[d]:
            print(f"warning: no checkpoint lists finished runs for {d}; skipping it")
        for tag in done[d]:
            mt = tag_re.match(tag)
            if mt:
                source[(mt.group(1), mt.group(2))] = d
    res = {}
    for (config, scenario), d in sorted(source.items()):
        tags = sorted(t for t in done[d] if t.startswith(f"{config}_{scenario}_"))
        print(f"{config} {scenario}: {len(tags)} runs from {d}")
        for tag in tags:
            res[tag] = metrics(d, tag, scenario, config, args.k, args.m, args.interval)
    configs = sorted({c for c, _ in source})
    scenarios = [s for s in SCENARIOS if any(s == sc for _, sc in source)]
    runs = 1 + max(int(t.rsplit("_", 1)[1]) for t in res)
    cells = summarise(res, configs, scenarios, runs)
    for c in cells:
        c["raw_dir"] = source[(c["config"], c["scenario"])]
    # The machine blocks come from the summary each raw folder was first written
    # with (on the testbed), not from the machine recomputing it.
    origin = {}
    for p in sorted(glob.glob(os.path.join(RESULTS_DIR, "e18_failure_*.json"))):
        with open(p) as f:
            d = json.load(f)
        if d.get("raw_dir") and not d.get("recomputed_from"):
            origin[os.path.basename(os.path.normpath(d["raw_dir"]))] = d
    machine = {}
    for d in dirs:
        o = origin.get(os.path.basename(os.path.normpath(d)))
        if o is None:
            print(f"warning: no original summary for {d}; machine block is this machine's")
        else:
            machine = dict(hardware=o["hardware"], reproducibility=o["reproducibility"])
    write_result("e18_failure", dict(k=args.k, m=args.m, interval_s=args.interval, hold=args.hold,
                                     runs=runs, cells=cells, recomputed_from=list(dirs), **machine))


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--configs", default="B3,B4")
    p.add_argument("--scenarios", default=",".join(SCENARIOS))
    p.add_argument("--k", type=int, default=5)
    p.add_argument("--m", type=int, default=8)
    p.add_argument("--interval", type=float, default=10)
    p.add_argument("--hold", type=int, default=20, help="intervals the fault lasts")
    p.add_argument("--runs", type=int, default=10)
    p.add_argument("--recompute", nargs="+", metavar="RAW_DIR",
                   help="rebuild the summary from raw folders instead of running")
    args = p.parse_args()
    if args.recompute:
        recompute(args.recompute, args)
        return
    ck = Checkpoint("e18", args)
    configs, scenarios = args.configs.split(","), args.scenarios.split(",")
    est = (args.hold + 6) * args.interval + 150
    # Cells interleave by round, so a stop between sittings falls between rounds.
    res = {}
    for i in range(args.runs):
        for config in configs:
            for scenario in scenarios:
                tag = f"{config}_{scenario}_{i}"
                res[tag] = ck.run(tag, lambda: one_run(config, scenario, args.k, args.m, args.interval,
                                                       args.hold, ck.raw, tag), est)
    cells = summarise(res, configs, scenarios, args.runs)
    ck.finish(write_result("e18_failure", dict(k=args.k, m=args.m, interval_s=args.interval, hold=args.hold,
                                               runs=args.runs, cells=cells, raw_dir=ck.raw,
                                               checkpoint=ck.meta())))


if __name__ == "__main__":
    main()
