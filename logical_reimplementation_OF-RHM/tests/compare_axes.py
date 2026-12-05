"""
Port axis against IP axis under persistent state and asynchronous timing (EV-5, EV-19).

Pairs every port-axis row (groups E20, E21 of s2_local_state_divergence.py)
with the IP-axis row of the same configuration (E1 reset control, E2, E3, E5,
E6) and tests equivalence of the collision rate with two one-sided tests at
the margin the published port-axis replication pre-specified (+-5 pp), at the
5% level: equivalent when the 90% interval of the difference lies inside
(-5, +5) pp. The standard error of each mean is recovered from its 95%
t-interval across 10 runs (hi - mean = t_{0.975,9} se); Welch degrees of
freedom.

Rows that fail equivalence with 10 runs are rerun on both axes with
--recheck-runs runs (default 50): DEAD v1.1 with a static key is close to
all-or-nothing per run, so 10 runs leave intervals of +-30 pp that cannot show
equivalence in either direction.

  python3 tests/compare_axes.py [--recheck-runs 50]
Writes documentation/results/s2_axis_equivalence.json.
"""

import argparse
import json
import math
import os
import sys
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "..", "documentation", "results")
SRC = os.path.join(RESULTS, "s2_local_state_divergence.json")
OUT = os.path.join(RESULTS, "s2_axis_equivalence.json")

MARGIN = 0.05
T975_9 = 2.262
PAIRS = {"E20": ("E1", "E2", "E3", "E6"), "E21": ("E5", "E6")}


def _t95_one_sided(df):
    """t_{0.95, df}, tabled; df from Welch is usually 15 to 18."""
    table = {5: 2.015, 8: 1.860, 9: 1.833, 10: 1.812, 12: 1.782, 14: 1.761, 16: 1.746, 18: 1.734,
             20: 1.725, 30: 1.697}
    for d in sorted(table, reverse=True):
        if df >= d:
            return table[d]
    return 2.015


def key(cfg):
    c = {k: v for k, v in cfg.items() if k not in ("group", "axis", "steps_factor")}
    return json.dumps(c, sort_keys=True)


def se_of(cell, runs):
    # Same t the harness used to build the interval (its T_CRIT, else 1.96).
    t = {10: T975_9, 20: 2.093}.get(runs, 1.96)
    return max(0.0, cell["hi"] - cell["mean"]) / t if runs >= 2 else 0.0


def compare(port, ip, metric="collision"):
    a, b = port["summary"][metric], ip["summary"][metric]
    sa, sb = se_of(a, port["runs"]), se_of(b, ip["runs"])
    diff = a["mean"] - b["mean"]
    se = math.sqrt(sa ** 2 + sb ** 2)
    if se == 0:
        lo = hi = diff
        df = 18
    else:
        num = se ** 4
        den = (sa ** 4 / (port["runs"] - 1) if sa else 0) + (sb ** 4 / (ip["runs"] - 1) if sb else 0)
        df = num / den if den else 18
        t = _t95_one_sided(df)
        lo, hi = diff - t * se, diff + t * se
    return dict(port=a["mean"], ip=b["mean"], diff=diff, ci90=(lo, hi), df=df,
                equivalent=-MARGIN < lo and hi < MARGIN)


def recheck(pairs, runs):
    """Rerun (port cfg, ip cfg) pairs with more runs on both axes and test again."""
    sys.path.insert(0, HERE)
    import s2_local_state_divergence as h
    jobs = []
    for port_cfg, ip_cfg in pairs:
        jobs += [(port_cfg, runs, f"{h.DEFAULT_SEED}|recheck"), (ip_cfg, runs, f"{h.DEFAULT_SEED}|recheck")]
    with ProcessPoolExecutor(max_workers=max(1, (os.cpu_count() or 2) - 1)) as ex:
        res = list(ex.map(h.run_config, jobs))
    out = []
    for i in range(0, len(res), 2):
        port, ip = res[i], res[i + 1]
        c = port["config"]
        row = dict(strategy=c["strategy"], mode=c["mode"], n=c["n"], m=c["m"], T=c["T"], epoch=c["epoch"],
                   runs=runs, **compare(port, ip))
        out.append(row)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recheck-runs", type=int, default=50)
    args = ap.parse_args()
    with open(SRC) as f:
        groups = json.load(f)["groups"]
    rows = []
    for pg, ip_groups in PAIRS.items():
        ip_index = {}
        for g in ip_groups:
            for r in groups.get(g, []):
                ip_index.setdefault(key(r["config"]), (g, r))
        for r in groups.get(pg, []):
            match = ip_index.get(key(r["config"]))
            c = r["config"]
            row = dict(group=pg, strategy=c["strategy"], mode=c["mode"], n=c["n"], k=c["k"], m=c["m"],
                       T=c["T"], epoch=c["epoch"], reset=c["reset"])
            if match is None:
                row.update(ip_group=None, port=r["summary"]["collision"]["mean"])
            else:
                row.update(ip_group=match[0], **compare(r, match[1]))
                row["_cfgs"] = (r["config"], match[1]["config"])
                if "entry_collision" in r["summary"]:
                    row["entry"] = compare(r, match[1], "entry_collision")
            rows.append(row)
    paired = [r for r in rows if r.get("ip_group")]
    failing = [r for r in paired if not r["equivalent"]]
    rechecked = recheck([r["_cfgs"] for r in failing], args.recheck_runs) if failing and args.recheck_runs else []
    for r in rows:
        r.pop("_cfgs", None)
    summary = dict(paired=len(paired), equivalent=sum(r["equivalent"] for r in paired),
                   unpaired=len(rows) - len(paired), margin=MARGIN,
                   not_equivalent=failing, recheck=rechecked,
                   equivalent_after_recheck=sum(r["equivalent"] for r in paired)
                   + sum(r["equivalent"] for r in rechecked))
    with open(OUT, "w") as f:
        json.dump(dict(summary=summary, rows=rows), f, indent=1)
    print(f"{summary['equivalent']}/{summary['paired']} paired configs equivalent at +-{MARGIN * 100:.0f} pp; "
          f"{summary['unpaired']} port rows without an IP counterpart")
    for r in summary["not_equivalent"]:
        print(f"  NOT equivalent: {r['group']} {r['mode']} {r['strategy']} n={r['n']} k={r['k']} m={r['m']} "
              f"T={r['T']} epoch={r['epoch']}: port {r['port'] * 100:.2f}% ip {r['ip'] * 100:.2f}% "
              f"90% CI of diff [{r['ci90'][0] * 100:.2f}, {r['ci90'][1] * 100:.2f}] pp")
    for r in rechecked:
        print(f"  recheck ({r['runs']} runs) {r['mode']} {r['strategy']} n={r['n']} m={r['m']} T={r['T']} "
              f"epoch={r['epoch']}: port {r['port'] * 100:.2f}% ip {r['ip'] * 100:.2f}% "
              f"90% CI [{r['ci90'][0] * 100:.2f}, {r['ci90'][1] * 100:.2f}] pp -> "
              f"{'equivalent' if r['equivalent'] else 'not shown equivalent'}")
    if rechecked:
        print(f"{summary['equivalent_after_recheck']}/{summary['paired']} equivalent after recheck")
    print(f"Wrote {os.path.relpath(OUT)}")


if __name__ == "__main__":
    main()
