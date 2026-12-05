#!/usr/bin/env python3
"""
Step 3 checks on the cost campaign (documentation/V2_COST_CHECKS.md).
Reads the tracked checkpoints, plus the E14, E17 and E19 raw folders, so it needs
the raw archive unpacked.

  python3 experiments/v2_checks.py [--out results/v2_cost/checks/step3.json]

checks: meter (E13 overhead pairs), drift (E13 and E14 by round), probes (E14
and E17 failed vs misdelivered, B0 shared addresses), dns (E14 DNS CPU per
resolution), e19 (B3 n = 9 failed mutations and withdrawals). Probe and cost
files are read whole, not cut to the measurement window; the difference is
under 0.01 points on misdelivery and 7 of 168 withdrawals.
"""
import argparse, glob, json, os, statistics as st
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.normpath(os.path.join(HERE, "..", "results", "v2_cost"))
RAW = os.path.join(RES, "raw")
CFG = ("B0", "B1", "B2", "B3", "B4")


def jl(p):
    with open(p) as f:
        return [json.loads(l) for l in f if l.strip()]


def ckpt(name):
    with open(os.path.join(RAW, name)) as f:
        return json.load(f)["done"]


def stats(xs):
    return dict(mean=st.mean(xs), median=st.median(xs), min=min(xs), max=max(xs))


def misdelivered(p):
    return p.get("ok") and p.get("served_by") != "h" + p["host"].split("-")[1]


def meter():
    d = ckpt("e13_181394a210.ckpt.done.json")
    on = [d[f"overhead_on_{i}"]["result"]["ctl_cpu_ms_per_mut"] for i in range(5)]
    off = [d[f"overhead_off_{i}"]["result"]["ctl_cpu_ms_per_mut"] for i in range(5)]
    pct = [100 * (a / b - 1) for a, b in zip(on, off)]
    return dict(on_ms=on, off_ms=off, paired_pct=pct, pct=stats(pct),
                pooled_pct=100 * (st.mean(on) / st.mean(off) - 1))


def drift():
    d = ckpt("e13_181394a210.ckpt.done.json")
    e13 = {}
    for I in (2, 30):
        b1 = [d[f"B1_I{I}_{i}"]["result"]["ctl_cpu_ms_per_mut"] for i in range(10)]
        cell = dict(B1_ms_by_round=b1, session_by_round=[d[f"B1_I{I}_{i}"]["session"] for i in range(10)])
        for c in ("B2", "B3", "B4"):
            x = [d[f"{c}_I{I}_{i}"]["result"]["ctl_cpu_ms_per_mut"] for i in range(10)]
            cell[f"{c}_over_B1"] = stats([a / b for a, b in zip(x, b1)])
            cell[f"{c}_minus_B1_ms"] = stats([a - b for a, b in zip(x, b1)])
        e13[f"I{I}"] = cell
    d = ckpt("e14_ae90edd75c.ckpt.done.json")
    e14 = {}
    for key in ("replicas_cpu_core_s_per_h", "dead_cpu_core_s_per_h"):
        by = {c: [d[f"{c}_{r}"]["result"][key] for r in range(5)] for c in CFG}
        over = {c: [by[c][r] - by["B1"][r] for r in range(5)] for c in ("B2", "B3", "B4")}
        e14[key] = dict(by_round=by, minus_B1_by_round=over,
                        minus_B1_rounds_1_to_4={c: stats(v[1:]) for c, v in over.items()},
                        minus_B1_all_rounds_median={c: st.median(v) for c, v in over.items()})
    return dict(e13=e13, e14=e14)


def probes():
    raw = os.path.join(RAW, "e14_20261029T224842Z")
    e14 = {}
    for c in CFG:
        runs = []
        for r in range(5):
            P = jl(f"{raw}/{c}_{r}_probe.jsonl")
            hosts = {}
            for p in P:
                hosts.setdefault(p["vip"], set()).add(p["host"])
            # only B0 holds addresses for the whole run; under mutation every address is reused
            shared = {v for v, h in hosts.items() if v and len(h) > 1} if c == "B0" else set()
            fail = [p for p in P if not p.get("ok")]
            runs.append(dict(n=len(P), failed=len(fail) / len(P),
                             misdelivered=sum(map(bool, map(misdelivered, P))) / len(P),
                             shared_vips=len(shared) if c == "B0" else None,
                             failed_on_shared=sum(p["vip"] in shared for p in fail) / max(1, len(fail))))
        e14[c] = dict(runs=runs, **{k: stats([x[k] for x in runs]) for k in ("failed", "misdelivered")})
    d = ckpt("e17_3da71561d2.ckpt.done.json")
    e17 = {}
    for c in CFG:
        rs = [d[f"{c}_{r}"]["result"] for r in range(5)]
        n = [len(jl(os.path.join(RAW, "e17_20261031T101654Z", f"{c}_{r}_probe.jsonl"))) for r in range(5)]
        e17[c] = stats([x["always"]["misdelivered"] / k for x, k in zip(rs, n)])
    return dict(e14=e14, e17_misdelivered=e17)


def dns():
    d = ckpt("e14_ae90edd75c.ckpt.done.json")
    raw = os.path.join(RAW, "e14_20261029T224842Z")
    out = {}
    for c in CFG:
        ms = []
        for r in range(5):
            res = d[f"{c}_{r}"]["result"]
            with open(f"{raw}/{c}_{r}_dns.json") as f:
                n = json.load(f)["resolve"]
            ms.append(1000 * res["resources"]["dns"]["cpu_core_s"] / n)
        out[c] = dict(core_s_per_h=stats([d[f"{c}_{r}"]["result"]["dns_cpu_core_s_per_h"] for r in range(5)]),
                      cpu_ms_per_resolution=stats(ms))
    return out


def e19():
    raw = glob.glob(os.path.join(RAW, "e19_*/"))[0]
    out = {}
    for n in (9, 25):
        t = Counter()
        for f in glob.glob(f"{raw}/B3_n{n}_*_cost_r*.jsonl"):
            for r in jl(f):
                if r.get("type") == "withdraw":
                    t["withdrawals"] += 1
                elif r.get("type") == "mutation":
                    t["ok" if r.get("ok") else "failed"] += 1
        out[f"n{n}"] = dict(withdrawals=t["withdrawals"], mutation_attempts=t["ok"] + t["failed"],
                            failed_frac=t["failed"] / (t["ok"] + t["failed"]))
    with open(sorted(glob.glob(os.path.join(RES, "e19_s2_network_coordinated_*.json")))[-1]) as f:
        cells = json.load(f)["cells"]
    for c in cells:
        if c["config"] == "B3":
            out[f"n{c['n']}"].update(collision_pct=c["collision_pct"]["mean"], unserved_pct=c["unserved_pct"]["mean"])
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", default=os.path.join(RES, "checks", "step3.json"))
    args = p.parse_args()
    out = dict(meter=meter(), drift=drift(), probes=probes(), dns=dns(), e19=e19())
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1)
    m = out["meter"]
    print(f"meter: pooled {m['pooled_pct']:+.1f}%, paired {', '.join(f'{x:+.1f}' for x in m['paired_pct'])}")
    for I, c in out["drift"]["e13"].items():
        print(f"E13 {I}: B1 {c['B1_ms_by_round'][0]:.2f} -> {c['B1_ms_by_round'][-1]:.2f} ms/mut; ratio to B1 "
              + ", ".join(f"{k[:2]} {c[k]['mean']:.2f} [{c[k]['min']:.2f}, {c[k]['max']:.2f}]"
                          for k in c if k.endswith("_over_B1")))
    e14 = out["drift"]["e14"]["replicas_cpu_core_s_per_h"]
    print("E14 ctl minus B1, round 0: " + ", ".join(f"{c} {v[0]:+.1f}" for c, v in e14["minus_B1_by_round"].items())
          + "; rounds 1-4 mean: " + ", ".join(f"{c} {v['mean']:+.1f}" for c, v in e14["minus_B1_rounds_1_to_4"].items()))
    for c, v in out["probes"]["e14"].items():
        print(f"E14 {c}: failed {100 * v['failed']['mean']:.2f}%, misdelivered {100 * v['misdelivered']['mean']:.2f}%, "
              + (f"shared vIPs {[x['shared_vips'] for x in v['runs']]}, " if c == "B0" else "")
              + f"E17 misdelivered "
              f"{100 * out['probes']['e17_misdelivered'][c]['mean']:.2f}%")
    for c, v in out["dns"].items():
        print(f"DNS {c}: {v['core_s_per_h']['mean']:.1f} core-s/h, {v['cpu_ms_per_resolution']['mean']:.2f} ms/resolution")
    for n, v in out["e19"].items():
        print(f"E19 B3 {n}: collision {v['collision_pct']:.2f}%, unserved {v['unserved_pct']:.2f}%, "
              f"failed mutations {100 * v['failed_frac']:.1f}%, withdrawals {v['withdrawals']}")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
