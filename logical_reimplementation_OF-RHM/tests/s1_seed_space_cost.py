"""
E11: what S1 costs an attacker, per weak-seed source (the S1 row of CLO-4).

S1 is closed by any CSPRNG (and since PEP 524 os.urandom blocks until the
kernel pool is initialised, so DEAD's own boot seeding is safe). The
camera-ready reported one weak source, int(time.time()) within +-60 s. This
table turns S1 into a cost statement over realistic weak seeds:

  seconds          int(time.time()), +-60 s                   121
  milliseconds     int(time.time() * 1000), +-60 s            1.2e5
  nanoseconds      time.time_ns(), +-60 s                     1.2e11 (extrapolated)
  pid              os.getpid(), default pid_max 32,768        32,768
  pid (systemd)    pid_max 4,194,304                          4.2e6
  seconds ^ pid    srand(time ^ getpid) idiom, +-60 s, 32,768 3.97e6 distinct seeds
  os.urandom(32)   2^256                                      infeasible (reference)

The victim is WeakBootProvider(seed) placing 5 hosts on a /24, as in
attacker_metrics.analyse_s1. Per-candidate cost is measured two ways: the
faithful replay (VIPPool + WeakBootProvider + assign_initial_vip, as in
analyse_s1) and the replay an attacker would write (random.Random(seed) and
the same choice sequence), which is checked to predict identically. Every
source up to about 1e7 candidates is searched exhaustively with the attacker
replay; for each, the true seed must be recovered, and we count how many
observed addresses (1, 2, 3, 5) the attacker needs before the true seed is the
only match. Larger spaces are extrapolated, single core and 64 cores.

Usage: python3 tests/s1_seed_space_cost.py [--repeats 2] [--workers N]
"""

import argparse
import json
import math
import os
import random
import secrets
import sys
import time
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, ROOT)

from controller.vip_allocator import HostRecord, VIPPool, WeakBootProvider

RESULTS = os.path.join(ROOT, "documentation", "results")
POOL = "10.0.1.0/24"
HOSTS = 5
OBSERVED = (1, 2, 3, 5)
WINDOW_S = 60
EXHAUSTIVE_LIMIT = 10_000_000
ADDRESSES = [str(a) for a in VIPPool(POOL).network.hosts()]


def _hosts():
    return [HostRecord(f"h{i}", f"host-{i}", f"10.0.0.{i}", "s1", 30) for i in range(1, HOSTS + 1)]


def faithful(seed):
    pool = VIPPool(POOL, entropy_provider=WeakBootProvider(seed=seed))
    return [pool.assign_initial_vip(h) for h in _hosts()]


def replay(seed):
    rng = random.Random(seed)
    free = list(ADDRESSES)
    out = []
    for _ in range(HOSTS):
        v = rng.choice(free)
        free.remove(v)
        out.append(v)
    return out


def _sources(rng):
    t = 1_760_000_000 + rng.randrange(10_000_000)
    t_ms = t * 1000 + rng.randrange(1000)
    pid = rng.randrange(300, 32_768)
    pid_big = rng.randrange(300, 4_194_304)
    return {
        "seconds": dict(truth=t, candidates=lambda: range(t - WINDOW_S, t + WINDOW_S + 1),
                        size=2 * WINDOW_S + 1),
        "milliseconds": dict(truth=t_ms,
                             candidates=lambda: range(t_ms - WINDOW_S * 1000, t_ms + WINDOW_S * 1000 + 1),
                             size=2 * WINDOW_S * 1000 + 1),
        "pid (pid_max 32,768)": dict(truth=pid, candidates=lambda: range(1, 32_768), size=32_767),
        "pid (systemd, 4,194,304)": dict(truth=pid_big, candidates=lambda: range(1, 4_194_304),
                                         size=4_194_303),
        "seconds ^ pid": dict(
            truth=t ^ pid,
            candidates=lambda: sorted({s ^ p for s in range(t - WINDOW_S, t + WINDOW_S + 1)
                                       for p in range(1, 32_768)}),
            size=None),
        "nanoseconds": dict(truth=None, candidates=None, size=2 * WINDOW_S * 10 ** 9 + 1),
        "os.urandom(32)": dict(truth=None, candidates=None, size=2 ** 256),
    }


def _search_chunk(args):
    seeds, truth = args
    matches = {k: 0 for k in OBSERVED}
    found = False
    for s in seeds:
        p = replay(s)
        for k in OBSERVED:
            if p[:k] == truth[:k]:
                matches[k] += 1
        if p == truth:
            found = found or True
    return matches, found


def _time(fn, seeds):
    t0 = time.perf_counter()
    for s in seeds:
        fn(s)
    return (time.perf_counter() - t0) / len(seeds)


def run(repeat, workers):
    rng = random.Random(secrets.randbits(64))
    probe = [rng.randrange(2 ** 40) for _ in range(10_000)]
    agree = all(faithful(s) == replay(s) for s in probe[:2_000])
    cost_faithful = _time(faithful, probe[:2_000])
    cost_replay = _time(replay, probe)
    rows = {}
    for name, src in _sources(rng).items():
        size = src["size"]
        row = dict(log2=None)
        if src["candidates"] is not None:
            cands = list(src["candidates"]())
            size = len(cands)
            truth = replay(src["truth"])
            chunks = [cands[i::workers * 4] for i in range(workers * 4)]
            t0 = time.perf_counter()
            with ProcessPoolExecutor(workers) as ex:
                parts = list(ex.map(_search_chunk, [(c, truth) for c in chunks]))
            wall = time.perf_counter() - t0
            matches = {k: sum(p[0][k] for p in parts) for k in OBSERVED}
            row.update(exhaustive=True, recovered=any(p[1] for p in parts), wall_s=wall,
                       workers=workers, matches_after=matches,
                       observations_for_unique=next((k for k in OBSERVED if matches[k] == 1), None))
        else:
            row.update(exhaustive=False)
        row.update(candidates=size, log2=math.log2(size),
                   one_core_s=size * cost_replay, cores64_s=size * cost_replay / 64,
                   expected_false_matches_5=size * math.prod(1 / (254 - i) for i in range(5)))
        rows[name] = row
    return dict(repeat=repeat, replay_matches_faithful=agree,
                cost_faithful_us=cost_faithful * 1e6, cost_replay_us=cost_replay * 1e6, rows=rows)


def _human(seconds):
    if seconds < 120:
        return f"{seconds:.2g} s"
    for unit, div in (("min", 60), ("h", 3600), ("days", 86400), ("years", 31_557_600)):
        if seconds / div < (60 if unit in ("min", "h") else 365 if unit == "days" else float("inf")):
            return f"{seconds / div:.3g} {unit}"
    return f"{seconds:.3g} s"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--out", default=os.path.join(RESULTS, "s1_seed_space_cost.json"))
    args = ap.parse_args()
    runs = [run(r, args.workers) for r in range(args.repeats)]
    for r in runs:
        print(f"\nrepeat {r['repeat']}: replay == faithful: {r['replay_matches_faithful']}; "
              f"cost faithful {r['cost_faithful_us']:.1f} us, attacker replay {r['cost_replay_us']:.2f} us")
        for name, row in r["rows"].items():
            ex = (f"recovered={row['recovered']} unique after {row['observations_for_unique']} obs "
                  f"(matches {row['matches_after']}) wall {row['wall_s']:.1f} s"
                  if row["exhaustive"] else "extrapolated")
            print(f"  {name:26s} N={row['candidates']:.3g} (2^{row['log2']:.1f})  "
                  f"1 core {_human(row['one_core_s'])}  64 cores {_human(row['cores64_s'])}  {ex}")
    costs = [r["cost_replay_us"] for r in runs]
    spread = (max(costs) - min(costs)) / min(costs)
    print(f"\nreplay cost spread across repeats: {spread * 100:.1f}%")
    with open(args.out, "w") as f:
        json.dump(dict(protocol=dict(pool=POOL, hosts=HOSTS, window_s=WINDOW_S, observed=OBSERVED,
                                     workers=args.workers, command="python3 tests/s1_seed_space_cost.py"),
                       runs=runs, replay_cost_spread=spread), f, indent=2)
    print(f"Results written to {os.path.relpath(args.out)}")


if __name__ == "__main__":
    main()
