"""
E9: the S3 hit model checked against the controller's real scheduler.

The published DEAD hit rates (Table attacker, S3 rows) apply the uniform window
ratio 2w/R with R = interval x 0.5, i.e. they assume the jitter range grows
with the mutation interval (R = 1.0 s at I = 2 s gives 20% at +-100 ms). The
deployed scheduler does not work that way. MutationScheduler polls every
U[1.0, 1.5] s whatever the interval, and a host fires at the first poll at or
after its deadline (last mutation + I). The delay after the deadline is then
set by the poll process alone:

  I = 1 s    every poll fires (gap >= 1 s): delay = gap - 1 ~ U[0, 0.5]
             P(hit, +-w) = 4w            -> 0.4 / 4.0 / 40 %
  I = 2 s    always the second poll: delay = g1 + g2 - 2, triangular on [0, 1]
             P(hit, +-w) = 4w - 4w^2     -> 0.4 / 4.0 / 36 %
  I = 30 s   ~24 polls on: forward recurrence of the poll renewal process,
             density (1 - F(x)) / E[X], flat 0.8 /s on [0, 1], falling to 0
             at 1.5; P(hit, +-w) = 1.6w  -> 0.16 / 1.6 / 16 %

(w = 1, 10, 100 ms.) The attacker knows the host's last mutation time and I,
and aims a window of +-w at the delay it expects, chosen to maximise hits on a
training half of each run and scored on the other half.

Protocol: a real MutationScheduler driven through poll_once on a simulated
clock, poll gaps U[1.0, 1.5] from a seeded PRNG (this measures the shape of
the schedule, not its entropy), one host, 10 runs x 10,000 mutations per
interval. No DEAD round-trip time is added, so delays are the scheduler's own.

Usage: python3 tests/s3_scheduler_model.py [--runs 10] [--mutations 10000]
"""

import argparse
import bisect
import json
import logging
import math
import os
import random
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, ROOT)

from controller.mutation import WAKE_CAP_S, MutationScheduler
from controller.vip_allocator import EntropyProvider, HostRecord, VIPPool

RESULTS = os.path.join(ROOT, "documentation", "results")
FIGURES = os.path.join(RESULTS, "figures")
POLL_MIN, POLL_MAX = 1.0, 1.5
WINDOWS = (0.001, 0.010, 0.100)
INTERVALS = (1, 2, 30)
T_CRIT_9 = 2.262


class _SeededProvider(EntropyProvider):
    def __init__(self, seed):
        self.rng = random.Random(seed)

    def choice(self, seq, **kwargs):
        return self.rng.choice(seq)

    def get_jitter(self, base_seconds, jitter_fraction=0.5, allow_fallback=True, context=None):
        return base_seconds + self.rng.random() * base_seconds * jitter_fraction


def simulate(interval, mutations, seed, hosts=1, start_spread=True, mutation_jitter_s=None):
    """
    Drive the real scheduler on a simulated clock. Returns (polls, fires):
    every poll (wake) time, and per host the list of its firing times. Hosts
    start at independent random phases of the interval (the S4c start offset).
    With mutation_jitter_s the scheduler runs in per-host mode and wakes as
    its _loop does: at the next due time, or WAKE_CAP_S later at most.
    """
    logging.disable(logging.CRITICAL)
    rng = random.Random(f"s3|{seed}")
    pool = VIPPool("10.0.2.0/24", reuse_timeout_s=0, entropy_provider=_SeededProvider(seed))
    records = [HostRecord(f"h{j}", f"host-{j}", f"10.0.0.{j + 1}", "s1", interval) for j in range(hosts)]
    t = 1_000.0
    for h in records:
        phase = rng.uniform(0, interval) if start_spread else 0.0
        pool._allocate_vip(h, pool.entropy_provider.choice(
            [v for v in pool.available_vips if v not in pool.in_use_map]), t - phase)
    scheduler = MutationScheduler(pool, records, mutation_jitter_s=mutation_jitter_s)
    index = {h.host_id: j for j, h in enumerate(records)}
    fires = [[] for _ in records]
    polls = []

    def fire(h, now):
        scheduler.mutate_host_at(h, now)
        fires[index[h.host_id]].append(now)

    while min(len(f) for f in fires) < mutations:
        if mutation_jitter_s:
            due = scheduler.next_due()
            t = min(t + WAKE_CAP_S, due if due is not None and due > t else t + WAKE_CAP_S)
        else:
            t += rng.uniform(POLL_MIN, POLL_MAX)
        polls.append(t)
        scheduler.poll_once(t, mutate=lambda h, now=t: fire(h, now))
    return polls, fires


def delays(fire_times, interval):
    return [b - (a + interval) for a, b in zip(fire_times, fire_times[1:])]


def best_window_rate(train, test, w, step=0.0005):
    """Centre chosen on train to maximise hits; hit rate on test."""
    train, test = sorted(train), sorted(test)
    hi = max(train) + w

    def hits(data, c):
        return bisect.bisect_right(data, c + w) - bisect.bisect_left(data, c - w)
    best, best_c = -1, 0.0
    c = 0.0
    while c <= hi:
        n = hits(train, c)
        if n > best:
            best, best_c = n, c
        c += step
    return hits(test, best_c) / len(test), best_c


def analytic(interval, w):
    if interval == 1:
        return 4 * w
    if interval == 2:
        return 4 * w - 4 * w * w
    return 2 * w / ((POLL_MIN + POLL_MAX) / 2)        # stationary: density 1/E[X]


def analytic_density(interval, x):
    if interval == 1:
        return 2.0 if 0 <= x <= 0.5 else 0.0
    if interval == 2:
        if 0 <= x <= 0.5:
            return 4 * x
        if 0.5 < x <= 1.0:
            return 4 * (1 - x)
        return 0.0
    if 0 <= x <= POLL_MIN:
        return 0.8
    if POLL_MIN < x <= POLL_MAX:
        return 0.8 * (POLL_MAX - x) / (POLL_MAX - POLL_MIN)
    return 0.0


def one_run(args):
    interval, mutations, seed = args
    _, fires = simulate(interval, mutations, seed)
    d = delays(fires[0], interval)
    rng = random.Random(f"split|{seed}")
    rng.shuffle(d)
    half = len(d) // 2
    train, test = d[:half], d[half:]
    out = {"delays_sample": sorted(d)[:: max(1, len(d) // 2000)], "min": min(d), "max": max(d),
           "mean": statistics.mean(d)}
    for w in WINDOWS:
        rate, centre = best_window_rate(train, test, w)
        out[f"hit_{int(w * 1000)}ms"] = rate
        out[f"centre_{int(w * 1000)}ms"] = centre
    return interval, seed, out, d


def ci(values):
    m = statistics.mean(values)
    half = T_CRIT_9 * statistics.stdev(values) / math.sqrt(len(values)) if len(values) > 1 else 0.0
    return dict(mean=m, lo=m - half, hi=m + half)


def plot(all_delays, path_stem):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 3, figsize=(10, 3.0), sharey=False)
    for ax, interval in zip(axes, INTERVALS):
        d = all_delays[interval]
        ax.hist(d, bins=np.linspace(0, 1.5, 61), density=True, color="#4e79a7", alpha=0.55,
                edgecolor="white", linewidth=0.4, label="Measured")
        xs = np.linspace(0, 1.5, 601)
        ax.plot(xs, [analytic_density(interval, x) for x in xs], color="black", linewidth=1.4,
                label="Analytic")
        ax.set_title(f"$I = {interval}$ s", fontsize=10)
        ax.set_xlabel("Firing delay after deadline (s)", fontsize=9)
        ax.set_xlim(0, 1.5)
        ax.grid(axis="y", linestyle=":", linewidth=0.6, alpha=0.7)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].set_ylabel("Density (1/s)", fontsize=9)
    axes[0].legend(fontsize=7.5, loc="center right", framealpha=0.9)
    fig.tight_layout()
    fig.savefig(path_stem + ".pdf", format="pdf", bbox_inches="tight")
    fig.savefig(path_stem + ".png", format="png", dpi=150, bbox_inches="tight")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--mutations", type=int, default=10_000)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--out", default=os.path.join(RESULTS, "s3_scheduler_model.json"))
    ap.add_argument("--figure", default=os.path.join(FIGURES, "fig_s3_delay_density"))
    args = ap.parse_args()
    jobs = [(i, args.mutations, s) for i in INTERVALS for s in range(args.runs)]
    per = {i: [] for i in INTERVALS}
    all_delays = {i: [] for i in INTERVALS}
    with ProcessPoolExecutor(args.workers) as ex:
        for interval, seed, out, d in ex.map(one_run, jobs):
            per[interval].append(out)
            all_delays[interval].extend(d)
    results = {}
    for interval in INTERVALS:
        row = {}
        for w in WINDOWS:
            key = f"hit_{int(w * 1000)}ms"
            row[key] = ci([r[key] for r in per[interval]])
            row[key]["analytic"] = analytic(interval, w)
        row["delay_min"] = min(r["min"] for r in per[interval])
        row["delay_max"] = max(r["max"] for r in per[interval])
        row["delay_mean"] = statistics.mean(r["mean"] for r in per[interval])
        results[str(interval)] = row
        cells = "  ".join(
            f"+-{int(w * 1000)}ms {row[f'hit_{int(w * 1000)}ms']['mean'] * 100:6.2f}% "
            f"({row[f'hit_{int(w * 1000)}ms']['lo'] * 100:.2f}-{row[f'hit_{int(w * 1000)}ms']['hi'] * 100:.2f}; "
            f"analytic {analytic(interval, w) * 100:.2f}%)" for w in WINDOWS)
        print(f"I={interval:2d}s  delay [{row['delay_min']:.3f}, {row['delay_max']:.3f}] s  {cells}")
    with open(args.out, "w") as f:
        json.dump(dict(protocol=dict(runs=args.runs, mutations=args.mutations, poll_gap="U[1.0, 1.5] s",
                                     windows_s=WINDOWS, intervals_s=INTERVALS,
                                     attacker="knows last mutation and I; centre fitted on half, scored on half",
                                     command="python3 tests/s3_scheduler_model.py"),
                       results=results), f, indent=2)
    os.makedirs(os.path.dirname(args.figure), exist_ok=True)
    plot(all_delays, args.figure)
    print(f"Results written to {os.path.relpath(args.out)}; figure {os.path.relpath(args.figure)}.pdf")


if __name__ == "__main__":
    main()
