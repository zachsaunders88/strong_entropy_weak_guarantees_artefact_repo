"""
E10: does the shared poll tick leak one host's timing through another's?

Every due host on a controller fires inside the same poll_once call, so all
hosts on a replica share one poll process. An attacker who watches any of the
replica's hosts sees every poll tick that fires one of them. Two attackers:

  tick predictor  Target host B. The attacker knows B's last mutation and I
                  (as in E9) and also sees the other hosts' mutations. At B's
                  deadline d it takes the last visible tick t0 < d (B's own
                  last mutation counts) and aims +-w at the most likely firing
                  time given d - t0 and the known U[1.0, 1.5] gap distribution
                  (Monte Carlo table, 50,000 draws per 5 ms of d - t0, up to
                  3 s; beyond that the stationary E9 aim d + 0.5 s). It ignores
                  the extra hint that the polls in between fired nothing, so it
                  is a lower bound on what such an attacker can do.
  oracle          The fraction of B's mutations that land within 1 ms of a
                  mutation of another host on the same replica: an observer of
                  a public host A learns, in real time, when internal host B
                  mutates.

Sweep: m in {1, 2, 5, 10, 25, 50} hosts per replica, I = 30 s, 10 runs x 2,000
intervals, the real MutationScheduler on a simulated clock (E9 harness).

Fix check (--mutation-jitter R): the same sweep with the scheduler in
per-host mode (each host fires at last + I + U[0, R], DEAD-drawn). The poll
model no longer applies, so the tick predictor there is model-free: it bins
d - t0 into 0.1 s bins up to 3 s (beyond that, aims relative to d), fits the
best centre per bin on half of each run and is scored on the other half. The
single-host baseline is 2w/R.

Decision gate (plan D4): adopt a per-host firing-time fix if the tick
predictor's P(hit, +-100 ms) exceeds the single-host baseline by more than
5 percentage points at m >= 5.

Usage: python3 tests/s3_tick_leakage.py [--runs 10] [--intervals 2000] [--mutation-jitter 7.5]
"""

import argparse
import bisect
import json
import math
import os
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from s3_scheduler_model import (POLL_MAX, POLL_MIN, RESULTS, T_CRIT_9, WINDOWS,
                                best_window_rate, simulate)

INTERVAL = 30
HOSTS = (1, 2, 5, 10, 25, 50)
TABLE_STEP = 0.005
TABLE_MAX = 3.0
MS = 0.001


def aim_table(draws=50_000, seed=0):
    """For each d - t0 on a 5 ms grid, the best +-w centre relative to t0."""
    rng = np.random.default_rng(seed)
    gaps = rng.uniform(POLL_MIN, POLL_MAX, size=(draws, 4)).cumsum(axis=1)
    table = {w: [] for w in WINDOWS}
    for k in range(int(TABLE_MAX / TABLE_STEP) + 1):
        delta = k * TABLE_STEP
        first = np.argmax(gaps >= delta, axis=1)
        fires = np.sort(gaps[np.arange(draws), first])
        for w in WINDOWS:
            hi = np.searchsorted(fires, fires + 2 * w, side="right")
            j = int(np.argmax(hi - np.arange(draws)))
            table[w].append(float(fires[j] + w))
    return table


def empirical_tick_attack(samples, w, seed):
    """samples: (delta, fire - t0, fire - d). Fit per delta bin on one half."""
    import random
    rng = random.Random(f"split|{seed}")
    samples = list(samples)
    rng.shuffle(samples)
    half = len(samples) // 2
    train, test = samples[:half], samples[half:]

    def key(s):
        return int(s[0] / 0.1) if s[0] <= TABLE_MAX else -1

    hits = 0
    for b in {key(s) for s in test}:
        tr = [s[2] if b == -1 else s[1] for s in train if key(s) == b]
        te = [s[2] if b == -1 else s[1] for s in test if key(s) == b]
        if not tr:
            continue
        rate, _ = best_window_rate(tr, te, w, step=0.001)
        hits += rate * len(te)
    return hits / len(test)


def one_run(args):
    m, intervals, seed, table, jitter = args
    polls, fires = simulate(INTERVAL, intervals, seed, hosts=m, mutation_jitter_s=jitter)
    target = fires[0]
    visible = sorted(t for j, f in enumerate(fires) if j != 0 for t in f)
    hits = {w: 0 for w in WINDOWS}
    coincide = 0
    n = 0
    samples = []
    for prev, fire in zip(target, target[1:]):
        d = prev + INTERVAL
        i = bisect.bisect_left(visible, d)
        t0 = max(prev, visible[i - 1] if i else prev)
        delta = d - t0
        samples.append((delta, fire - t0, fire - d))
        for w in WINDOWS:
            if delta <= TABLE_MAX:
                centre = t0 + table[w][int(round(delta / TABLE_STEP))]
            else:
                centre = d + 0.5
            hits[w] += bool(abs(fire - centre) <= w)
        j = bisect.bisect_left(visible, fire - MS)
        coincide += bool(j < len(visible) and visible[j] <= fire + MS)
        n += 1
    ticks_with_mutation = len({round(t, 9) for f in fires for t in f})
    if jitter:
        rates = {f"hit_{int(w * 1000)}ms": empirical_tick_attack(samples, w, seed) for w in WINDOWS}
    else:
        rates = {f"hit_{int(w * 1000)}ms": hits[w] / n for w in WINDOWS}
    clusters = len({round(f[-1], 9) for f in fires})
    return m, dict(rates, oracle=coincide / n, visible_tick_fraction=ticks_with_mutation / len(polls),
                   final_clusters=clusters)


def ci(values):
    mean = statistics.mean(values)
    half = T_CRIT_9 * statistics.stdev(values) / math.sqrt(len(values)) if len(values) > 1 else 0.0
    return dict(mean=mean, lo=mean - half, hi=mean + half)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--intervals", type=int, default=2_000)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--mutation-jitter", type=float, default=None,
                    help="per-host firing jitter R in seconds (the fix); default the shared poll")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if args.out is None:
        name = "s3_tick_leakage.json" if not args.mutation_jitter else "s3_tick_leakage_per_host.json"
        args.out = os.path.join(RESULTS, name)
    table = aim_table()
    jobs = [(m, args.intervals, 100 + s, table, args.mutation_jitter)
            for m in HOSTS for s in range(args.runs)]
    per = {m: [] for m in HOSTS}
    with ProcessPoolExecutor(args.workers) as ex:
        for m, out in ex.map(one_run, jobs):
            per[m].append(out)
    results = {}
    for m in HOSTS:
        results[str(m)] = {k: ci([r[k] for r in per[m]]) for k in per[m][0]}
        results[str(m)]["oracle_expected"] = 1 - (1 - 1 / 24) ** (m - 1)
        r = results[str(m)]
        print(f"m={m:2d}  " + "  ".join(
            f"+-{int(w * 1000)}ms {r[f'hit_{int(w * 1000)}ms']['mean'] * 100:6.2f}% "
            f"({r[f'hit_{int(w * 1000)}ms']['lo'] * 100:.2f}-{r[f'hit_{int(w * 1000)}ms']['hi'] * 100:.2f})"
            for w in WINDOWS)
            + f"  oracle {r['oracle']['mean'] * 100:5.1f}% (approx {r['oracle_expected'] * 100:.1f}%)"
            + f"  visible ticks {r['visible_tick_fraction']['mean'] * 100:5.1f}%"
            + f"  clusters at end {r['final_clusters']['mean']:.1f}")
    base = results["1"]["hit_100ms"]["mean"]
    worst = max(results[str(m)]["hit_100ms"]["mean"] for m in HOSTS if m >= 5)
    adopt = bool(worst - base > 0.05)
    print(f"\nGate D4: baseline {base * 100:.1f}%, max at m>=5 {worst * 100:.1f}% -> "
          f"{'ADOPT the per-host fix' if adopt else 'no fix needed'}")
    with open(args.out, "w") as f:
        json.dump(dict(protocol=dict(interval_s=INTERVAL, hosts=HOSTS, runs=args.runs,
                                     intervals=args.intervals, windows_s=WINDOWS,
                                     mutation_jitter_s=args.mutation_jitter,
                                     command="python3 tests/s3_tick_leakage.py"
                                             + (f" --mutation-jitter {args.mutation_jitter}"
                                                if args.mutation_jitter else "")),
                       results=results, gate=dict(baseline=base, max_m_ge_5=worst, adopt=adopt)),
                  f, indent=2)
    print(f"Results written to {os.path.relpath(args.out)}")


if __name__ == "__main__":
    main()
