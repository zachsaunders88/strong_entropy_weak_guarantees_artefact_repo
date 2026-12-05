"""
S2 local-state divergence: does epoch-key coordination survive replica-local
pool state, and which coordination strategy keeps both?

Every published S2 coordinated harness (s2_collision_scaling.py,
s2_extended_runs.py, s2_port_axis_replication.py, s2_epoch_rotation.py) resets
the host before each draw: it deletes the host's in_use_map entry and clears
current_vip, so _release_vip never runs and history_by_host stays empty. Every
replica therefore shuffles an identical candidate list, which is the
precondition the 0/10,000 result depends on. They also mutate every replica in
lockstep, whereas the deployed MutationScheduler fires each host on its own
deadline, polls at 1.0-1.5 s, and gives clones independent start offsets (S4c).

This harness removes both simplifications.

  E1  Failure characterisation. The published mechanism (VIPPool.choose_new_vip,
      unmodified) with persistent local state, lockstep timing. Sweeps the reuse
      window T, replica count k, pool size n, hosts per replica m, and key
      cadence. Includes a reset-harness control that must reproduce 0%.
  E2  Strategy comparison, lockstep timing.
  E3  Strategy comparison, asynchronous timing: each host mutates at
      t + I + U[0, f*I] from a random phase, and collisions are measured on
      concurrent holdings rather than per step.
  E4  Robustness of the drifting-lane safety argument: quarantine set below
      the maximum mutation gap, and per-replica clock skew on epoch boundaries
      with and without a matching quarantine margin.
  E5  Pool-size sweep at the controller defaults (k=5, m=1, T=2, one key per
      interval, asynchronous timing), locating each strategy against the
      capacity bound floor(n/k) >= m+T. Feeds plot_s2_pool_size_sweep.py.
  E6  DEAD v2.0 as implemented in controller/ (strategy dead_v2: sliding-window
      partition) against the E3/E5 regimes, its drift rate, and the E4
      robustness conditions.
  E10b  Per-host firing jitter R = f*I (WS4, S3/S2 trade-off): f in {0, 0.01,
      0.05, 0.1, 0.25, 0.5}, n in {25, 249}, m in {1, 5}, k=5, T=2, dead_v2,
      quarantine (1+f)*I. The S3 column is the analytic per-host hit rate at
      +-100 ms and I = 30 s, 2w/R (measured on the scheduler in E10).
  E20  Port axis (EV-5): the E1 reset control and the E2/E3 regimes for
      uncoordinated, DEAD v1.1 and DEAD v2.0, on ports 49157-49165 (n=9) and
      wider windows, through the same VIPPool code (from_candidates). Each row
      pairs with the IP-axis row of the same config; compare_axes.py tests
      equivalence.
  E21  Mutation-space sweep on the port axis (EV-19): the E5/E6 sizes, plus
      port-scale pools up to the Linux default ephemeral range (n = 28,232),
      against the generalised collision expression P(n, k). Feeds
      plot_s2_mutation_space.py.
  E22  Replica-count sweep at n=9 (EV-4), k = 2..7: the published harness
      (lockstep, reset before each draw) for uncoordinated and DEAD v1.1, and
      the deployed regime (persistent state, asynchronous, T=2, one key per
      interval) for uncoordinated, v1.1 and v2.0. Feeds plot_s2_scaling.py.

Strategies are defined in s2_coordination_strategies.py.

Metrics
  collision     Lockstep: fraction of steps after which any address is held by
                two hosts. Async: fraction of time any address is held by two
                hosts, plus the per-mutation probability that the new address
                is already held elsewhere.
  failure       Draws with no eligible address; the mutation aborts (fail-loud)
                and the host keeps its address.
  reuse_viol    Draws that took an address the reuse policy excludes.
  churn         Fraction of draws whose address differs from the previous one.
  attacker_hit  Hit rate of an observer who records a host's last W addresses,
                drops the T most recent (the reuse policy excludes them), and
                guesses uniformly among the rest. 1/(n-T) for uniform selection
                over the whole pool; 1.0 when the address never moves.

Time is measured in mutation intervals (I = 1). T is the reuse window in
intervals: T=1 excludes only the current address, T=2 also the previous one.
history_by_host is pruned to the reuse window between draws; entries older than
the window can never affect _is_recently_used, so this changes run time only.

Statistics: steps within a run are serially dependent once local state persists,
so CIs are taken across the independent runs (t-interval), not across steps.

Usage:
  python3 tests/s2_local_state_divergence.py                # all groups
  python3 tests/s2_local_state_divergence.py --group E1 --quick
"""

import argparse
import collections
import heapq
import json
import math
import os
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor

REPO_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.abspath(REPO_ROOT))
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from controller.vip_allocator import HostRecord
from s2_coordination_strategies import (
    COORDINATED, STRATEGIES, EpochClockProvider, EpochKeyService,
)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# n=9 reproduces the headline /28 regime (14 usable, .1-.5 reserved).
# n=25 and n=249 are a /27 and a /24 with the same five reservations.
POOLS = {
    9:   [f"10.0.1.{i}" for i in range(6, 15)],
    25:  [f"10.0.3.{i}" for i in range(6, 31)],
    249: [f"10.0.2.{i}" for i in range(6, 255)],
}

# E5 pool sizes. Sizes not in POOLS are drawn from 10.0.4.0/24 with the same
# five reservations, so the shared pool is still sorted and keyed identically.
SWEEP_SIZES = (9, 10, 12, 14, 15, 16, 18, 20, 25, 30, 40, 50, 64, 80, 100, 128, 160, 200, 249)
SWEEP_STRATEGIES = ("uncoordinated", "dead_v1_1", "drifting_lane")
# dead_v2 swaps per epoch; None is the controller default (the mixing floor
# n ln n / 120, 11.5 for n=249 and 0.34 for n=15).
V2_SWAPS = (None, 24, 48)


# Port axis: the published window starts at 49152 with the first five ports
# reserved, so n=9 is 49157-49165 (s2_port_axis_replication.py). Windows too
# large for the IANA dynamic range (16,379 ports above 49157) use the Linux
# default ephemeral range, 32768-60999 (28,232 ports). All five digits, so the
# string sort the lanes use is the numeric order.
PORT_BASE = 49157
EPHEMERAL = (32768, 60999)


def pool_of(n, axis="ip"):
    if axis == "port":
        if n <= 65535 - PORT_BASE + 1:
            return [str(PORT_BASE + i) for i in range(n)]
        lo, hi = EPHEMERAL
        if n > hi - lo + 1:
            raise ValueError(f"port pool {n} exceeds the ephemeral range")
        return [str(lo + i) for i in range(n)]
    if n in POOLS:
        return POOLS[n]
    if not 1 <= n <= 249:
        raise ValueError(f"pool size {n} does not fit a /24 with five reservations")
    return [f"10.0.4.{i}" for i in range(6, 6 + n)]

SCOPE           = "s2-local-state-divergence"
NUM_RUNS        = 10
STEPS_PER_RUN   = 1_000      # lockstep steps, or async duration in intervals
ATTACKER_WINDOW = 100
JITTER_FRAC     = 0.5        # async: next mutation at t + I + U[0, f*I]
DEFAULT_SEED    = 2026

RESULTS_PATH = os.path.join(
    os.path.dirname(__file__), "..", "documentation", "results",
    "s2_local_state_divergence.json",
)

T_CRIT = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 9: 2.262, 19: 2.093}


def config(group, mode, strategy, n, k, m=1, T=0, epoch=None, swaps=1,
           reset=False, **robustness):
    # robustness keys (q_factor, skew, margin) are only set for E4, so the
    # seeds derived from the other groups' configs stay unchanged.
    return dict(group=group, mode=mode, strategy=strategy, n=n, k=k, m=m, T=T,
                epoch=epoch, swaps=swaps, reset=reset, **robustness)


def build_groups():
    groups = {"E1": [], "E2": [], "E3": [], "E4": [], "E5": [], "E6": [], "E10b": [],
              "E20": [], "E21": [], "E22": []}

    # E1: published mechanism with persistent local state.
    for k in range(2, 8):
        for T in (0, 1, 2, 3, 4, 6):
            for epoch in (None, 1):
                groups["E1"].append(config("E1", "sync", "dead_v1_1", 9, k, T=T, epoch=epoch))
    for T in (0, 1, 2, 3, 4, 6):
        groups["E1"].append(config("E1", "sync", "uncoordinated", 9, 5, T=T))
    for T in (0, 1, 2, 5, 10, 30):
        for epoch in (None, 1):
            groups["E1"].append(config("E1", "sync", "dead_v1_1", 249, 5, T=T, epoch=epoch))
        groups["E1"].append(config("E1", "sync", "uncoordinated", 249, 5, T=T))
    for T in (0, 2):
        for k in (2, 3, 4):
            groups["E1"].append(config("E1", "sync", "dead_v1_1", 9, k, m=2, T=T))
        groups["E1"].append(config("E1", "sync", "dead_v1_1", 249, 5, m=2, T=T))
    groups["E1"].append(config("E1", "sync", "dead_v1_1", 9, 5, T=2, reset=True))
    groups["E1"].append(config("E1", "sync", "dead_v1_1", 9, 5, T=2, epoch=1, reset=True))

    # E2 and E3: strategy comparison.
    regimes = [
        (9,   1, (0, 1, 2)),
        (25,  1, (0, 2)),
        (249, 1, (0, 2, 10)),
        (249, 2, (0, 2, 10)),
    ]
    # dead_v2 has its own group (E6): it needs one key per interval and a swap
    # rate at or above the mixing floor, which these sweeps do not give it.
    for strategy in (s for s in STRATEGIES if s != "dead_v2"):
        for n, m, Ts in regimes:
            for T in Ts:
                for epoch in (None, 1):
                    groups["E2"].append(config("E2", "sync", strategy, n, 5, m=m, T=T, epoch=epoch))
                for epoch in (None, 1, 15):
                    groups["E3"].append(config("E3", "async", strategy, n, 5, m=m, T=T, epoch=epoch))
    # Drift-rate sweep for the proposed strategy.
    for swaps in (4, 16, 32, 64):
        for m, T in ((1, 0), (1, 2), (1, 10), (2, 2)):
            groups["E3"].append(config("E3", "async", "drifting_lane", 249, 5, m=m, T=T, epoch=1, swaps=swaps))

    # E4: break the two operational assumptions the safety argument rests on.
    for q_factor in (0.0, 0.5, 0.75, 1.0):
        groups["E4"].append(config("E4", "async", "drifting_lane", 249, 5, T=2, epoch=1, swaps=32,
                                   q_factor=q_factor, skew=0.0, margin=False))
    for skew in (0.05, 0.1, 0.25):
        for margin in (False, True):
            groups["E4"].append(config("E4", "async", "drifting_lane", 249, 5, T=2, epoch=1, swaps=32,
                                       q_factor=1.0, skew=skew, margin=margin))

    # E5: pool-size sweep at the controller defaults.
    for n in SWEEP_SIZES:
        for strategy in SWEEP_STRATEGIES:
            groups["E5"].append(config("E5", "async", strategy, n, 5, T=2, epoch=1))

    # E6: DEAD v2.0 controller implementation.
    for n in SWEEP_SIZES:
        groups["E6"].append(config("E6", "async", "dead_v2", n, 5, T=2, epoch=1, swaps=None))
    for n, m, Ts in ((25, 1, (0, 10)), (249, 1, (0, 10)), (249, 2, (0, 2, 10))):
        for T in Ts:
            groups["E6"].append(config("E6", "async", "dead_v2", n, 5, m=m, T=T, epoch=1, swaps=None))
    for swaps in V2_SWAPS[1:]:
        groups["E6"].append(config("E6", "async", "dead_v2", 249, 5, T=2, epoch=1, swaps=swaps))
    for q_factor in (0.0, 0.5, 0.75):
        groups["E6"].append(config("E6", "async", "dead_v2", 249, 5, T=2, epoch=1, swaps=None,
                                   q_factor=q_factor, skew=0.0, margin=False))
    for skew in (0.1, 0.25):
        for margin in (False, True):
            groups["E6"].append(config("E6", "async", "dead_v2", 249, 5, T=2, epoch=1, swaps=None,
                                       q_factor=1.0, skew=skew, margin=margin))

    # E10b: per-host firing jitter (the jitter_frac key only appears here, so
    # the other groups' seeds are unchanged).
    for f in E10B_FRACS:
        for n in (25, 249):
            for m in (1, 5):
                groups["E10b"].append(config("E10b", "async", "dead_v2", n, 5, m=m, T=2, epoch=1,
                                             swaps=None, jitter_frac=f))

    # E20: port axis (EV-5). Same configs as the IP rows they pair with, plus axis.
    groups["E20"].append(config("E20", "sync", "dead_v1_1", 9, 5, T=2, reset=True, axis="port"))
    groups["E20"].append(config("E20", "sync", "dead_v1_1", 9, 5, T=2, epoch=1, reset=True, axis="port"))
    for strategy in ("uncoordinated", "dead_v1_1"):
        for n, m, Ts in regimes:
            for T in Ts:
                for epoch in (None, 1):
                    groups["E20"].append(config("E20", "sync", strategy, n, 5, m=m, T=T, epoch=epoch,
                                                axis="port"))
                for epoch in (None, 1, 15):
                    groups["E20"].append(config("E20", "async", strategy, n, 5, m=m, T=T, epoch=epoch,
                                                axis="port"))
    # v2.0 needs one key per interval and refuses swap rates below the mixing
    # floor, so it runs at the controller default (pairs with E6 where E6 has
    # the same n, m, T).
    for n, m, Ts in regimes:
        for T in Ts:
            groups["E20"].append(config("E20", "async", "dead_v2", n, 5, m=m, T=T, epoch=1, swaps=None,
                                        axis="port"))

    # E21: mutation-space sweep on the port axis (EV-19), E5/E6 configs plus axis.
    for n in SWEEP_SIZES:
        for strategy in ("uncoordinated", "dead_v1_1"):
            groups["E21"].append(config("E21", "async", strategy, n, 5, T=2, epoch=1, axis="port"))
        groups["E21"].append(config("E21", "async", "dead_v2", n, 5, T=2, epoch=1, swaps=None, axis="port"))
    # Port scale. v1.1 shuffles the whole candidate list on every draw, which is
    # too slow at these sizes; its gap to uncoordinated is already established
    # across 9..249. Longer runs because the expected rate is ~k(k-1)/2n.
    for n in LARGE_PORT_SIZES:
        groups["E21"].append(config("E21", "async", "uncoordinated", n, 5, T=2, epoch=1, axis="port",
                                    steps_factor=LARGE_STEPS_FACTOR))
        groups["E21"].append(config("E21", "async", "dead_v2", n, 5, T=2, epoch=1, swaps=None, axis="port"))

    # E22: replica-count sweep at n=9 (EV-4).
    for k in range(2, 8):
        for strategy in ("uncoordinated", "dead_v1_1"):
            groups["E22"].append(config("E22", "sync", strategy, 9, k, T=0, epoch=None, reset=True))
            groups["E22"].append(config("E22", "async", strategy, 9, k, T=2, epoch=1))
        groups["E22"].append(config("E22", "async", "dead_v2", 9, k, T=2, epoch=1, swaps=None))
    return groups


LARGE_PORT_SIZES = (1024, 4096, 16379, 28232)
LARGE_STEPS_FACTOR = 5


E10B_FRACS = (0.0, 0.01, 0.05, 0.1, 0.25, 0.5)


def s3_hit_per_host(f, interval_s=30.0, w=0.1):
    """Per-host firing: P(hit, +-w) = 2w / R with R = f * I (1 when R = 0)."""
    return 1.0 if f == 0 else min(1.0, 2 * w / (f * interval_s))


# ---------------------------------------------------------------------------
# Fleet construction and shared mechanics
# ---------------------------------------------------------------------------

def _build_fleet(cfg, service, run_seed, quarantine, clock_offsets=None):
    cls = STRATEGIES[cfg["strategy"]]
    pools, hosts = [], []
    for r in range(cfg["k"]):
        provider = EpochClockProvider(service, random.Random(f"{run_seed}|replica|{r}"))
        if clock_offsets:
            provider.clock_offset = clock_offsets[r]
        kwargs = dict(entropy_provider=provider, reuse_timeout_s=cfg["T"])
        if cfg["strategy"] in COORDINATED:
            kwargs.update(replica_id=str(r), coordination_scope=SCOPE, fleet_size=cfg["k"])
        if cfg["strategy"] == "drifting_lane":
            kwargs.update(swaps_per_epoch=cfg["swaps"], quarantine_s=quarantine)
        elif cfg["strategy"] == "dead_v2":
            kwargs.update(swaps_per_epoch=cfg["swaps"], quarantine_s=quarantine)
        pools.append(cls.build(pool_of(cfg["n"], cfg.get("axis", "ip")), **kwargs))
        hosts.append([
            HostRecord(f"r{r}h{j}", f"host-{r}-{j}", f"10.0.0.{r * 10 + j + 1}", "s1", 1)
            for j in range(cfg["m"])
        ])
    return pools, hosts


def _mutate(pool, host, now, reset):
    """
    One mutation. Returns (address, failed, reuse_violation). A failed draw
    keeps the old address.
    """
    if reset:
        # Published-harness behaviour: forget the host before every draw.
        for v, hid in list(pool.in_use_map.items()):
            if hid == host.host_id:
                del pool.in_use_map[v]
        host.current_vip = None
    old = host.current_vip
    violations = pool.reuse_violations
    try:
        new = pool.choose_new_vip(host, now)
        return new, False, pool.reuse_violations > violations
    except RuntimeError:
        # choose_new_vip released the address before failing; restore it.
        if old is not None:
            pool.in_use_map[old] = host.host_id
            host.current_vip = old
            hist = pool.history_by_host.get(host.host_id)
            if hist and hist[-1] == (old, now):
                hist.pop()
        return old, True, False


def _prune(pool, now):
    horizon = now - pool.reuse_timeout_s
    for hid, entries in pool.history_by_host.items():
        if entries and entries[0][1] <= horizon:
            pool.history_by_host[hid] = [e for e in entries if e[1] > horizon]


class _DrawStats:
    """Per-run draw-level accumulators shared by both timing modes."""

    def __init__(self, T):
        self.T = T
        self.draws = self.failures = self.reuse = 0
        self.churn = self.churn_opp = 0
        self.attacker_hit = 0.0
        self.attacker_opp = 0
        self.seen = collections.defaultdict(lambda: collections.deque(maxlen=ATTACKER_WINDOW))

    def record(self, host_id, old, new, failed, reuse_violation):
        self.draws += 1
        self.failures += failed
        self.reuse += reuse_violation
        if old is not None:
            self.churn_opp += 1
            self.churn += new != old
        seen = self.seen[host_id]
        if len(seen) == ATTACKER_WINDOW:
            recent = set(list(seen)[-self.T:]) if self.T else set()
            support = set(seen) - recent or set(seen)
            self.attacker_opp += 1
            if new in support:
                self.attacker_hit += 1.0 / len(support)
        seen.append(new)


def _run_summary(stats, extra):
    out = dict(
        failure=stats.failures / stats.draws,
        reuse_viol=stats.reuse / stats.draws,
        churn=stats.churn / stats.churn_opp if stats.churn_opp else 0.0,
        attacker_hit=stats.attacker_hit / stats.attacker_opp if stats.attacker_opp else float("nan"),
        draws=stats.draws,
    )
    out.update(extra)
    return out


# ---------------------------------------------------------------------------
# Lockstep timing
# ---------------------------------------------------------------------------

def _steps(cfg):
    return STEPS_PER_RUN * cfg.get("steps_factor", 1)


def run_sync(cfg, run_seed):
    steps = _steps(cfg)
    service = EpochKeyService(epoch_length=cfg["epoch"], seed=run_seed)
    pools, hosts = _build_fleet(cfg, service, run_seed, quarantine=1.0)
    stats = _DrawStats(cfg["T"])
    collision_steps = 0

    for step in range(steps + 1):
        service.now = float(step)
        for pool, replica_hosts in zip(pools, hosts):
            for host in replica_hosts:
                old = host.current_vip
                new, failed, viol = _mutate(pool, host, float(step), cfg["reset"])
                if step > 0:
                    stats.record(host.host_id, old, new, failed, viol)
            _prune(pool, float(step))
        if step == 0:
            continue
        held = collections.Counter(h.current_vip for rh in hosts for h in rh)
        collision_steps += any(c > 1 for c in held.values())

    return _run_summary(stats, dict(collision=collision_steps / steps))


# ---------------------------------------------------------------------------
# Asynchronous timing
# ---------------------------------------------------------------------------

def run_async(cfg, run_seed):
    interval = 1.0
    frac = cfg.get("jitter_frac", JITTER_FRAC)
    max_gap = interval * (1 + frac)
    timing = random.Random(f"{run_seed}|timing")
    # Each replica's clock is offset by U[-skew, skew]; it reads epoch
    # boundaries, quarantine deadlines and reuse timestamps on its own clock.
    skew = cfg.get("skew", 0.0)
    offsets = [timing.uniform(-skew, skew) for _ in range(cfg["k"])]
    quarantine = cfg.get("q_factor", 1.0) * max_gap + (2 * skew if cfg.get("margin") else 0.0)
    service = EpochKeyService(epoch_length=cfg["epoch"], seed=run_seed)
    pools, hosts = _build_fleet(cfg, service, run_seed, quarantine, offsets)
    stats = _DrawStats(cfg["T"])

    held = collections.Counter()
    for pool, replica_hosts in zip(pools, hosts):
        for host in replica_hosts:
            new, _, _ = _mutate(pool, host, offsets[pools.index(pool)], False)
            held[new] += 1
    dup = sum(1 for c in held.values() if c > 1)

    queue = [(timing.uniform(0, interval), r, j)
             for r in range(cfg["k"]) for j in range(cfg["m"])]
    heapq.heapify(queue)

    warmup = 2 * max_gap
    horizon = warmup + _steps(cfg) * interval
    collided_time = 0.0
    entry_hits = entry_opp = 0
    last_t = warmup
    events = 0

    while queue[0][0] < horizon:
        t, r, j = heapq.heappop(queue)
        if t > warmup:
            if dup:
                collided_time += t - max(last_t, warmup)
            last_t = t
        service.now = t
        pool, host = pools[r], hosts[r][j]
        old = host.current_vip
        new, failed, viol = _mutate(pool, host, t + offsets[r], False)
        if new != old:
            held[old] -= 1
            if held[old] == 1:
                dup -= 1
            if t > warmup:
                entry_opp += 1
                entry_hits += held[new] > 0
            held[new] += 1
            if held[new] == 2:
                dup += 1
        elif t > warmup:
            entry_opp += 1
        if t > warmup:
            stats.record(host.host_id, old, new, failed, viol)
        heapq.heappush(queue, (t + interval + timing.uniform(0, frac * interval), r, j))
        events += 1
        if events % (cfg["k"] * cfg["m"]) == 0:
            for p in pools:
                _prune(p, t)

    if dup:
        collided_time += horizon - last_t
    return _run_summary(stats, dict(
        collision=collided_time / (horizon - warmup),
        entry_collision=entry_hits / entry_opp if entry_opp else 0.0,
    ))


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

def _t_interval(values):
    n = len(values)
    mean = sum(values) / n
    if n < 2:
        return mean, mean, mean
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))
    half = T_CRIT.get(n - 1, 1.96) * sd / math.sqrt(n)
    return mean, max(0.0, mean - half), mean + half


def run_config(args):
    cfg, runs, seed = args
    runner = run_sync if cfg["mode"] == "sync" else run_async
    per_run = []
    for i in range(runs):
        run_seed = None if seed is None else f"{seed}|{json.dumps(cfg, sort_keys=True)}|{i}"
        per_run.append(runner(cfg, run_seed))
    summary = {}
    for metric in per_run[0]:
        values = [r[metric] for r in per_run]
        mean, lo, hi = _t_interval(values)
        summary[metric] = dict(mean=mean, lo=lo, hi=hi, max=max(values))
    return dict(config=cfg, runs=runs, summary=summary)


def _fmt(cell, pct=True):
    if pct:
        return f"{cell['mean'] * 100:6.2f}%"
    return f"{cell['mean']:.4f}"


def print_table(group, results):
    print(f"\n{'=' * 118}\n{group}\n{'=' * 118}")
    head = (f"{'mode':5} {'strategy':14} {'n':>4} {'k':>2} {'m':>2} {'T':>3} {'epoch':>6} {'S':>3} "
            f"{'collision':>10} {'entry':>8} {'failure':>8} {'reuse':>8} {'churn':>8} {'attack':>8}")
    print(head)
    print("-" * len(head))
    for res in results:
        c, s = res["config"], res["summary"]
        epoch = "static" if c["epoch"] is None else str(c["epoch"])
        name = c["strategy"] + ("*" if c["reset"] else "")
        entry = _fmt(s["entry_collision"]) if "entry_collision" in s else f"{'-':>7}"
        swaps = (str(c["swaps"] or "dflt") if c["strategy"] in ("drifting_lane", "dead_v2") else "-")
        if "q_factor" in c:
            name = f"q={c['q_factor']:.2f} s={c['skew']:.2f}{'+m' if c['margin'] else ''}"
        if "jitter_frac" in c:
            name = f"f={c['jitter_frac']:.2f} s3={s3_hit_per_host(c['jitter_frac']) * 100:.1f}%"
        print(f"{c['mode']:5} {name:14} {c['n']:>4} {c['k']:>2} {c['m']:>2} {c['T']:>3} {epoch:>6} "
              f"{swaps:>3} {_fmt(s['collision']):>10} {entry:>8} {_fmt(s['failure']):>8} "
              f"{_fmt(s['reuse_viol']):>8} {_fmt(s['churn']):>8} {_fmt(s['attacker_hit']):>8}")
    print("* = published-harness reset before each draw (control)")


def main():
    global STEPS_PER_RUN
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--group", choices=["E1", "E2", "E3", "E4", "E5", "E6", "E10b", "E20", "E21",
                                            "E22", "all"], default="all")
    parser.add_argument("--quick", action="store_true", help="2 runs x 200 steps smoke test")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    parser.add_argument("--seed", default=str(DEFAULT_SEED),
                        help="master seed; 'none' for OS entropy")
    parser.add_argument("--out", default=RESULTS_PATH)
    args = parser.parse_args()

    runs = 2 if args.quick else NUM_RUNS
    if args.quick:
        STEPS_PER_RUN = 200
    seed = None if args.seed.lower() == "none" else args.seed

    groups = build_groups()
    selected = list(groups) if args.group == "all" else [args.group]
    started = time.time()
    all_results = {}
    with ProcessPoolExecutor(max_workers=args.workers, initializer=_set_steps,
                             initargs=(STEPS_PER_RUN,)) as ex:
        for g in selected:
            results = list(ex.map(run_config, [(c, runs, seed) for c in groups[g]]))
            all_results[g] = results
            print_table(g, results)

    meta = dict(runs=runs, steps_per_run=STEPS_PER_RUN, attacker_window=ATTACKER_WINDOW,
                jitter_frac=JITTER_FRAC, seed=seed, elapsed_s=round(time.time() - started, 1))
    if not args.quick:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        existing = {}
        if os.path.exists(args.out):
            with open(args.out) as f:
                existing = json.load(f).get("groups", {})
        existing.update(all_results)
        with open(args.out, "w") as f:
            json.dump(dict(meta=meta, groups=existing), f, indent=1)
        print(f"\nResults written to {os.path.relpath(args.out)}")
    print(f"Elapsed {meta['elapsed_s']} s")


def _set_steps(steps):
    global STEPS_PER_RUN
    STEPS_PER_RUN = steps


if __name__ == "__main__":
    main()
