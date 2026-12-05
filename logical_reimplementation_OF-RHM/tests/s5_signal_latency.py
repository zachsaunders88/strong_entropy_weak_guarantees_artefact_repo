"""
E8: S5 fault-to-signal latency under DEAD v2.0.

S5 is a governance failure nobody sees. With every v2.0 fault now on a signal
path, the question is how long each takes to show. A fault is injected at a
random phase into a running controller and the time until its DeadHealth
leaves 'healthy' is measured, polling every 10 ms.

Live faults (real DEAD subprocesses, a real MutationScheduler thread in the
deployed per-host mode, R = I/4, waking at the next due host or after
U[0.5, 1.0] s drawn from DEAD; --shared-poll for the legacy scheduler polling
every U[1.0, 1.5] s; mutation interval I = 2 s, DEAD epoch length L = 2 s):

  unreachable_refused    DEAD stops answering (connection refused)
  unreachable_blackhole  DEAD accepts but never answers (requests time out)
  reseeder_dead          DEAD's reseeder dies (DEAD_TEST_KILL_RESEEDER_AFTER);
                         latency is measured from its last successful reseed
  secret_changed         the replica is switched to a DEAD with another secret
                         (static lanes, n = 254, lane 0 of 3)

Analytic bounds. The scheduler calls DEAD at every wake (the wake delay, or
the poll jitter), and a wake that mutates calls choice() first, whose timeout
is 1.0 s. Per-host mode: a lost DEAD shows within one wake (at most 1.0 s)
plus 1.0 s; a dead reseeder (stale after 0.6 s) within 0.6 + 1.0 s; a changed
secret at the host's next key fetch, its next mutation, at most I + R away,
plus one wake of slack. Shared poll: MAX_POLL_GAP_S = 1.5 s sleep + 1.0 s of
round trips; 0.6 + 1.5 s; I + 1.5 s.

Simulated rows (no latency measured live):
  fleet_split            a replica whose DEAD has another secret joins a leased
                         fleet: refused at acquire, so it never serves (address
                         time held must be zero)
  snapshot_clone         E7's membership scenario (s2_fleet_sim): time from the
                         clone to both copies dropping the forked lease, scaled
                         to I = 30 s. Bound: two renewals (TTL/3 = 30 s each)
                         plus one poll gap.

Usage: python3 tests/s5_signal_latency.py [--trials 50] [--clone-runs 10]
"""

import argparse
import json
import logging
import math
import os
import random
import secrets
import socket
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import requests

from controller.health import DeadHealth
from controller.mutation import MAX_POLL_GAP_S, WAKE_CAP_S, MutationScheduler
from controller.vip_allocator import DeadEntropyProvider, HostRecord, VIPPool

RESULTS = os.path.join(ROOT, "documentation", "results", "s5_signal_latency.json")
INTERVAL = 2
EPOCH_L = 2.0
POLL_SLEEP_MAX = 1.5
STALE_AFTER = 5 * 0.10 * 1.2
JITTER = INTERVAL / 4                # controller default R = I/4
CHOICE_TIMEOUT = 1.0
BOUNDS_SHARED = {
    "unreachable_refused": MAX_POLL_GAP_S,
    "unreachable_blackhole": MAX_POLL_GAP_S,
    "reseeder_dead": STALE_AFTER + POLL_SLEEP_MAX,
    "secret_changed": INTERVAL + POLL_SLEEP_MAX,
}
BOUNDS_PER_HOST = {
    "unreachable_refused": WAKE_CAP_S + CHOICE_TIMEOUT,
    "unreachable_blackhole": WAKE_CAP_S + CHOICE_TIMEOUT,
    "reseeder_dead": STALE_AFTER + WAKE_CAP_S,
    "secret_changed": INTERVAL + JITTER + WAKE_CAP_S,
}
SHARED_POLL = False


# ---------------------------------------------------------------------------
# DEAD processes
# ---------------------------------------------------------------------------

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Dead:
    def __init__(self, **env):
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        full = dict(os.environ, PYTHONPATH=ROOT, DEAD_EPOCH_LENGTH_S=str(EPOCH_L), **env)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "controller.dead.server:app",
             "--port", str(self.port), "--host", "127.0.0.1", "--log-level", "warning"],
            env=full, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                requests.get(f"{self.url}/status", timeout=0.2)
                return
            except requests.RequestException:
                time.sleep(0.05)
        raise RuntimeError("DEAD did not start")

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=5)


class Blackhole:
    """Accepts TCP connections (via the backlog) and never answers."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(512)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"


REFUSED_URL = "http://127.0.0.1:9"


# ---------------------------------------------------------------------------
# One trial
# ---------------------------------------------------------------------------

def _controller(url, lanes=False):
    health = DeadHealth()
    provider = DeadEntropyProvider(url, health=health)
    if lanes:
        pool = VIPPool("10.0.2.0/24", reuse_timeout_s=4, entropy_provider=provider,
                       replica_id="0", coordination_scope="e8")
        pool.configure_lanes(3, epoch_length_s=EPOCH_L,
                             quarantine_s=INTERVAL + JITTER + MAX_POLL_GAP_S + 1.0)
    else:
        pool = VIPPool("10.0.2.0/24", reuse_timeout_s=4, entropy_provider=provider)
    hosts = [HostRecord(f"h{j}", f"host-{j}", f"10.0.0.{j + 1}", "s1", INTERVAL) for j in range(2)]
    for h in hosts:
        pool.assign_initial_vip(h)
    scheduler = MutationScheduler(pool, hosts, health=health, startup_timeout_s=5,
                                  mutation_jitter_s=None if SHARED_POLL else JITTER)
    scheduler.start()
    return health, provider, pool, scheduler


def _await_signal(health, since, timeout=15.0):
    deadline = since + timeout
    while time.time() < deadline:
        if health.status != "healthy":
            return time.time() - since
        time.sleep(0.01)
    return float("nan")


def trial_unreachable(dead_url, target_url, rng):
    health, provider, _, scheduler = _controller(dead_url)
    try:
        time.sleep(rng.uniform(2.0, 5.0))          # random phase against the poll loop
        if health.status != "healthy":
            return dict(latency=float("nan"), note="not healthy before fault")
        fault = time.time()
        provider.server_url = target_url
        return dict(latency=_await_signal(health, fault))
    finally:
        scheduler.running = False


def trial_reseeder(rng):
    kill_after = rng.randint(10, 30)              # 1.0 to 3.6 s after DEAD starts
    dead = Dead(DEAD_TEST_KILL_RESEEDER_AFTER=str(kill_after))
    try:
        health, _, _, scheduler = _controller(dead.url)
        try:
            # Wait for DEAD's last successful reseed, then for the signal.
            while requests.get(f"{dead.url}/status").json()["reseed_count"] < kill_after:
                time.sleep(0.02)
            last = requests.get(f"{dead.url}/status").json()["last_reseed_ts"]
            latency = _await_signal(health, last)
            dead_side = requests.get(f"{dead.url}/health").json()
            return dict(latency=latency, dead_reported=dead_side["status"],
                        kill_after=kill_after)
        finally:
            scheduler.running = False
    finally:
        dead.stop()


def trial_secret(dead_a, dead_b, rng):
    health, provider, pool, scheduler = _controller(dead_a.url, lanes=True)
    try:
        time.sleep(rng.uniform(3.0, 6.0))
        if health.status != "healthy":
            return dict(latency=float("nan"), note="not healthy before fault")
        fault = time.time()
        provider.server_url = dead_b.url
        latency = _await_signal(health, fault)
        withdrawn = all(h.current_vip is None for h in scheduler.hosts)
        return dict(latency=latency, split=bool(pool.coordination_split), withdrawn=withdrawn)
    finally:
        scheduler.running = False


# ---------------------------------------------------------------------------
# Simulated rows
# ---------------------------------------------------------------------------

def fleet_split(runs):
    from test_dead_v2_resilience import _sidecar_fleet
    held = []
    for r in range(runs):
        clock, replicas = _sidecar_fleet(send_fingerprint=True)
        refused = replicas[1]
        time_held = 0
        for step in range(200):
            clock.t = 1_000.0 + step * 0.4
            for pool, lease, hosts in replicas:
                lease.tick(clock.t, hosts)
                for h in hosts:
                    try:
                        pool.choose_new_vip(h, clock.t)
                    except RuntimeError:
                        pass
            time_held += len(refused[0].in_use_map)
        held.append(time_held)
    return dict(runs=runs, address_steps_held_by_refused_replica=held,
                refused_every_run=all(h == 0 for h in held))


def snapshot_clone(runs):
    from s2_membership_experiment import membership
    logging.disable(logging.CRITICAL)
    seconds = [membership(n=64, seed=s)["clone_detection"] * 30.0 for s in range(runs)]
    return seconds


# ---------------------------------------------------------------------------

def summarise(values, bound):
    ok = [v for v in values if not math.isnan(v)]
    ok.sort()
    p95 = ok[min(len(ok) - 1, math.ceil(0.95 * len(ok)) - 1)] if ok else float("nan")
    return dict(n=len(values), missed=len(values) - len(ok),
                median=statistics.median(ok) if ok else float("nan"), p95=p95,
                max=max(ok) if ok else float("nan"), bound=bound,
                exceed=sum(v > bound for v in ok))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--trials", type=int, default=50)
    ap.add_argument("--clone-runs", type=int, default=10)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--shared-poll", action="store_true", help="legacy scheduler (no per-host firing)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    global SHARED_POLL
    SHARED_POLL = args.shared_poll
    if args.out is None:
        args.out = RESULTS if not SHARED_POLL else RESULTS.replace(".json", "_shared_poll.json")
    bounds = BOUNDS_SHARED if SHARED_POLL else BOUNDS_PER_HOST
    logging.disable(logging.CRITICAL)
    master = random.Random(int.from_bytes(secrets.token_bytes(8), "big"))
    started = time.time()

    raw = {}
    dead_a = Dead(DEAD_EPOCH_SECRET=secrets.token_hex(32))
    dead_b = Dead(DEAD_EPOCH_SECRET=secrets.token_hex(32))
    hole = Blackhole()
    try:
        jobs = {
            "unreachable_refused": lambda rng: trial_unreachable(dead_a.url, REFUSED_URL, rng),
            "unreachable_blackhole": lambda rng: trial_unreachable(dead_a.url, hole.url, rng),
            "reseeder_dead": trial_reseeder,
            "secret_changed": lambda rng: trial_secret(dead_a, dead_b, rng),
        }
        for name, job in jobs.items():
            seeds = [master.getrandbits(32) for _ in range(args.trials)]
            with ThreadPoolExecutor(args.workers) as pool:
                raw[name] = list(pool.map(lambda s: job(random.Random(s)), seeds))
            print(f"{name}: done ({time.time() - started:.0f} s)", flush=True)
    finally:
        dead_a.stop()
        dead_b.stop()

    rows = {name: summarise([t["latency"] for t in trials], bounds[name]) for name, trials in raw.items()}
    rows["reseeder_dead"]["dead_reported_degraded"] = sum(
        t.get("dead_reported") == "degraded" for t in raw["reseeder_dead"])
    rows["secret_changed"]["split_and_withdrawn"] = sum(
        bool(t.get("split")) and bool(t.get("withdrawn")) for t in raw["secret_changed"])
    split = fleet_split(args.clone_runs)
    clone = snapshot_clone(args.clone_runs)
    clone_bound = 2 * 30.0 + MAX_POLL_GAP_S
    rows["snapshot_clone"] = summarise(clone, clone_bound)

    for name, row in rows.items():
        print(f"{name:24s} n={row['n']:3d} missed={row['missed']}  median {row['median']:.3f} s  "
              f"p95 {row['p95']:.3f} s  max {row['max']:.3f} s  bound {row['bound']:.3f} s  "
              f"exceed {row['exceed']}")
    print(f"fleet_split              refused in every run: {split['refused_every_run']}")

    out = dict(protocol=dict(interval_s=INTERVAL, epoch_length_s=EPOCH_L, trials=args.trials,
                             scheduler="shared poll" if SHARED_POLL else f"per-host, R = {JITTER} s",
                             clone_runs=args.clone_runs, poll_sleep="U[1.0, 1.5] s",
                             max_poll_gap_s=MAX_POLL_GAP_S, stale_after_s=STALE_AFTER,
                             signal="controller DeadHealth.status leaves 'healthy'",
                             command="python3 tests/s5_signal_latency.py" + (" --shared-poll" if SHARED_POLL else "")),
               rows=rows, fleet_split=split, raw={k: [t["latency"] for t in v] for k, v in raw.items()},
               clone_detection_s=clone, elapsed_s=time.time() - started)
    with open(args.out, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nResults written to {os.path.relpath(args.out)}")


if __name__ == "__main__":
    main()
