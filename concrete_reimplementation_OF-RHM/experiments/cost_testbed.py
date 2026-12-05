"""
Run one configuration on the multi-replica testbed and collect everything
the cost experiments read (E13 to E19). Needs root (Mininet).

    from cost_testbed import TestbedRun
    with TestbedRun("B3", k=5, m=8, interval_s=30, raw_dir=d) as run:
        run.start_probe(rate=1.0)
        run.measure(600)                 # samples resources, flows, state
    data = run.collect()
"""

import glob
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import PROJECT_DIR, config_env, dead_env, read_jsonl  # noqa: E402

sys.path.insert(0, os.path.join(PROJECT_DIR, "tools"))
from resource_sampler import Sampler, summarise  # noqa: E402

from topology.ofrhm_multi_topo import STATE_GLOB, Testbed  # noqa: E402

ROLES = dict(replicas="ofrhm_v2_app.py", dead="uvicorn dead.server", ovs="ovs-vswitchd",
             dns="dns_server.py", prober="cost_prober.py")


class TestbedRun:
    def __init__(self, config, k, m, interval_s, raw_dir, pool_cidr="10.0.1.0/24", lanes=None,
                 pool_size=None, link_delay=None, extra_env=None, per_replica=None,
                 warmup_s=None, lease_ttl_s=None, tag=None, state_sample_s=None):
        self.config, self.k, self.m, self.interval_s = config, k, m, interval_s
        self.tag = tag or config
        self.raw_dir = raw_dir
        self.pool_cidr, self.lanes, self.pool_size = pool_cidr, lanes, pool_size
        self.link_delay, self.extra_env, self.per_replica = link_delay, extra_env or {}, per_replica
        self.warmup_s = warmup_s if warmup_s is not None else min(2 * interval_s, 60)
        self.lease_ttl_s = lease_ttl_s
        self.state_sample_s = state_sample_s
        self.tb = None
        self.windows = []
        self._stop = threading.Event()
        self._threads = []
        self.paths = dict(
            cost=os.path.join(raw_dir, f"{self.tag}_cost_r{{r}}.jsonl"),
            res=os.path.join(raw_dir, f"{self.tag}_res.jsonl"),
            probe=os.path.join(raw_dir, f"{self.tag}_probe.jsonl"),
            flows=os.path.join(raw_dir, f"{self.tag}_flows.jsonl"),
            state=os.path.join(raw_dir, f"{self.tag}_state.jsonl"),
            dns=os.path.join(raw_dir, f"{self.tag}_dns.json"),
            events=os.path.join(raw_dir, f"{self.tag}_events.jsonl"),
        )

    # -- lifecycle -----------------------------------------------------------

    def env(self):
        e = config_env(self.config, self.interval_s, self.lanes if self.lanes else self.k)
        e.update(OFRHM_COSTMETER=self.paths["cost"], OFRHM_COSTMETER_EVERY=5)
        if self.pool_size:
            e["OFRHM_POOL_SIZE"] = self.pool_size
        e.update(self.extra_env)
        return e

    def __enter__(self):
        self.tb = Testbed(self.k, self.m, self.pool_cidr, self.link_delay).build()
        self.event("build")
        self.dead_env = dead_env(self.interval_s, lease_ttl_s=self.lease_ttl_s)
        self.tb.start(dead_env=self.dead_env,
                      replica_env=self.env(), per_replica=self.per_replica,
                      dns_count_file=self.paths["dns"])
        self.event("started")
        self.sampler = Sampler(ROLES, self.paths["res"], 1.0).start()
        self._spawn(self._flow_loop)
        if self.state_sample_s:
            self._spawn(self._state_loop)
        time.sleep(self.warmup_s)
        self.event("warm")
        return self

    def __exit__(self, *exc):
        self._stop.set()
        for t in self._threads:
            t.join(timeout=5)
        self.sampler.stop()
        self.tb.client.cmd("pkill -f cost_prober.py")
        self.tb.client.cmd("pkill iperf3")
        self.tb.stop()
        return False

    def _spawn(self, fn):
        t = threading.Thread(target=fn, daemon=True)
        t.start()
        self._threads.append(t)

    def event(self, name, **kw):
        with open(self.paths["events"], "a") as f:
            f.write(json.dumps(dict(ts=time.time(), event=name, **kw)) + "\n")

    # -- workload and samplers ---------------------------------------------------

    def host_names(self):
        return [f"host-{i + 1}" for i in range(self.k * self.m)]

    def start_probe(self, rate=1.0, resolve="always", duration_s=10 ** 6, hosts=None, out=None):
        hosts = ",".join(hosts or self.host_names())
        out = out or self.paths["probe"]
        self.tb.client.cmd(f"cd {PROJECT_DIR} && python3 experiments/cost_prober.py --hosts {hosts} "
                           f"--rate {rate} --resolve {resolve} --duration {duration_s} --out {out} "
                           f"> /dev/null 2>&1 &")
        self.event("probe", rate=rate, resolve=resolve)

    def measure(self, duration_s, label="main"):
        t0 = time.time()
        self.event("measure_start", label=label)
        time.sleep(duration_s)
        t1 = time.time()
        self.event("measure_end", label=label)
        self.windows.append((label, t0, t1))
        return t0, t1

    def _flow_loop(self):
        with open(self.paths["flows"], "a") as f:
            while not self._stop.is_set():
                f.write(json.dumps(dict(ts=time.time(), core=self.tb.flow_count("s101"))) + "\n")
                self._stop.wait(1.0)

    def _state_loop(self):
        """Ground truth for S2 (E19): any vIP held by two hosts across replicas."""
        with open(self.paths["state"], "a") as f:
            while not self._stop.is_set():
                held, unserved, total = {}, [], 0
                for path in glob.glob(STATE_GLOB):
                    try:
                        with open(path) as sf:
                            st = json.load(sf)
                    except Exception:
                        continue
                    for name, h in st.get("hosts", {}).items():
                        total += 1
                        if h.get("current_vip"):
                            held.setdefault(h["current_vip"], []).append(name)
                        else:
                            unserved.append(name)
                dup = {v: n for v, n in held.items() if len(n) > 1}
                f.write(json.dumps(dict(ts=time.time(), dup=dup, unserved=len(unserved),
                                        unserved_hosts=unserved, total=total)) + "\n")
                self._stop.wait(self.state_sample_s)

    def restart_dead(self, down_s=5.0):
        """Kill DEAD and start it again with the same secret (its lease table is lost)."""
        self.tb.dead.cmd("pkill -f 'uvicorn dead.server'")
        self.event("dead_killed")
        time.sleep(down_s)
        # A restart, not a first start: leases taken before it may still be live.
        self.tb.start_dead({k: v for k, v in self.dead_env.items() if k != "DEAD_LEASE_FRESH"})
        self.event("dead_restarted")

    # -- results -------------------------------------------------------------------

    def cost_records(self):
        recs = []
        for r in range(self.k + 4):
            recs.extend(read_jsonl(self.paths["cost"].format(r=r)))
        return recs

    def collect(self, label="main"):
        win = next((w for w in self.windows if w[0] == label), None)
        t0, t1 = (win[1], win[2]) if win else (None, None)
        recs = self.cost_records()
        in_win = [r for r in recs if t0 is None or t0 <= r.get("ts", 0) <= t1]
        probe = [r for r in read_jsonl(self.paths["probe"]) if t0 is None or t0 <= r["ts"] <= t1]
        flows = [r for r in read_jsonl(self.paths["flows"]) if t0 is None or t0 <= r["ts"] <= t1]
        return dict(config=self.config, tag=self.tag, k=self.k, m=self.m, interval_s=self.interval_s,
                    window=(t0, t1), cost=in_win, all_cost=recs, probe=probe, flows=flows,
                    resources=summarise(self.paths["res"], t0, t1),
                    state=[r for r in read_jsonl(self.paths["state"]) if t0 is None or t0 <= r["ts"] <= t1])
