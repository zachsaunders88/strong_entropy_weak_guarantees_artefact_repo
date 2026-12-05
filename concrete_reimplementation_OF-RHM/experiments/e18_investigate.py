#!/usr/bin/env python3
"""
E18 follow-up checks on the raw run folders (documentation/E18_INVESTIGATION.md).
Needs the raw archive unpacked.

  python3 experiments/e18_investigate.py results/v2_cost/raw/e18_20261101T043411Z <check>

checks: item1 (probe failure vs unserved), item2 / item2sum (duplicate vIPs),
loopgap <tag> (one replica's timeline round the fault), item3, transient,
recovery (recomputed), b4wd, misc
"""
import glob, json, os, statistics as st, sys
from collections import Counter

RAW = sys.argv[1]
SC = ("one_drop", "all_drop", "degraded", "restart")
K, M = 5, 8


def jl(p):
    with open(p) as f:
        return [json.loads(l) for l in f if l.strip()]


def load(tag):
    ev = jl(f"{RAW}/{tag}_events.jsonl")
    cost = [r for i in range(K) for r in jl(f"{RAW}/{tag}_cost_r{i}.jsonl")]
    return dict(ev={e["event"]: e for e in ev}, evlist=ev, state=jl(f"{RAW}/{tag}_state.jsonl"),
                probe=jl(f"{RAW}/{tag}_probe.jsonl"), health=jl(f"{RAW}/{tag}_health.jsonl"), cost=cost)


def rep_of(host):
    n = int(host.split("-")[1])
    return (n - 1) // M


what = sys.argv[2]

if what == "item1":
    for cfg in ("B3", "B4"):
        for sc in ("one_drop", "all_drop"):
            rows = []
            for i in range(10):
                d = load(f"{cfg}_{sc}_{i}")
                t0, t1 = d["ev"]["fault"]["ts"], d["ev"]["clear"]["ts"]
                pr = [p for p in d["probe"] if p["ts"] >= t0]
                aff = [p for p in pr if rep_of(p["host"]) == 0] if sc == "one_drop" else pr
                oth = [p for p in pr if rep_of(p["host"]) != 0] if sc == "one_drop" else []
                st_ = [s for s in d["state"] if s["ts"] >= t0]
                uns = sum(s["unserved"] for s in st_) / len(st_)
                fail = lambda ps: sum(not p.get("ok") for p in ps) / len(ps) if ps else float("nan")
                hold = [p for p in aff if t0 <= p["ts"] < t1]
                rows.append((uns / (M if sc == "one_drop" else K * M), fail(aff), fail(oth), fail(hold)))
            m = [st.mean(c) for c in zip(*rows)]
            print(f"{cfg} {sc}: unserved frac of affected hosts {m[0]:.3f}, probe fail affected {m[1]:.3f}, "
                  f"other hosts {m[2]:.4f}, affected during hold {m[3]:.3f}")

if what == "item2":
    for tag in sorted(os.path.basename(p)[:-len("_state.jsonl")] for p in glob.glob(f"{RAW}/*_state.jsonl")):
        d = load(tag)
        dups = [s for s in d["state"] if s["dup"]]
        if not dups:
            continue
        t0 = d["ev"]["fault"]["ts"]
        wd = sorted((r["ts"] - t0, r.get("replica"), r.get("host"), r.get("vip"), r.get("reason"))
                    for r in d["cost"] if r.get("type") == "withdraw")
        print(f"\n{tag}: {len(dups)} dup samples; clear at {d['ev']['clear']['ts'] - t0:.1f}")
        for s in dups:
            print(f"  dup t={s['ts'] - t0:7.2f} {s['dup']}")
        for w in wd[:12]:
            print(f"  withdraw t={w[0]:7.2f} replica={w[1]} host={w[2]} vip={w[3]} reason={w[4]}")

if what == "withdraw_fields":
    d = load(sys.argv[3])
    for r in d["cost"]:
        if r.get("type") == "withdraw":
            print(r)
            break
    print([e for e in d["evlist"]])

if what == "item3":
    for cfg in ("B3", "B4"):
        for sc in ("restart", "one_drop"):
            print(f"\n{cfg} {sc}")
            for i in range(10):
                d = load(f"{cfg}_{sc}_{i}")
                t0 = d["ev"]["fault"]["ts"]
                h = d["health"]
                bad = [x for x in h if x["ts"] >= t0 and not (x["status"] == "healthy" and x["placed"] == M)]
                last_bad = max(bad, key=lambda x: x["ts"]) if bad else None
                kinds = Counter((x["status"], x["placed"]) for x in bad)
                print(f"  run {i}: last bad t={last_bad['ts'] - t0:6.1f} r{last_bad['replica']} "
                      f"{last_bad['status']}/{last_bad['placed']}; clear {d['ev']['clear']['ts'] - t0:.1f}; "
                      f"bad kinds {dict(kinds)}" if last_bad else f"  run {i}: never bad")

if what == "item2sum":
    for tag in sorted(os.path.basename(p)[:-len("_state.jsonl")] for p in glob.glob(f"{RAW}/*_state.jsonl")):
        d = load(tag)
        dups = [s for s in d["state"] if s["dup"]]
        if not dups:
            continue
        t0 = d["ev"]["fault"]["ts"]
        muts = sorted((r for r in d["cost"] if r.get("type") == "mutation" and r.get("ok")), key=lambda r: r["ts"])
        wd = {}
        for r in d["cost"]:
            if r.get("type") == "withdraw":
                wd.setdefault(f"host-{r['host'][1:]}", []).append(r["ts"] - t0)
        seen = {}
        for s in dups:
            for vip, hosts in s["dup"].items():
                key = (vip, tuple(sorted(hosts)))
                if key in seen:
                    seen[key][1] = s["ts"] - t0
                    continue
                info = []
                for h in hosts:
                    last = [r for r in muts if f"host-{r['host'][1:]}" == h and r["new"] == vip and r["ts"] <= s["ts"]]
                    got = last[-1]["ts"] - t0 if last else None
                    info.append(f"{h}(r{rep_of(h)} got {'pre-start' if got is None else f'{got:.1f}'}"
                                f"{', wd ' + ','.join(f'{w:.1f}' for w in wd.get(h, [])) if h in wd else ''})")
                seen[key] = [s["ts"] - t0, s["ts"] - t0, info]
        print(tag)
        for (vip, _), (a, b, info) in seen.items():
            print(f"  {vip} {a:6.1f}-{b:6.1f}  " + "  ".join(info))

if what == "loopgap":
    tag = sys.argv[3]
    d = load(tag)
    t0 = d["ev"]["fault"]["ts"]
    r0 = sorted((r for r in d["cost"] if r.get("replica") == 0 and r.get("type") in ("mutation", "withdraw", "counters")
                 and -15 <= r["ts"] - t0 <= 60), key=lambda r: r["ts"])
    prev = None
    for r in r0:
        t = r["ts"] - t0
        extra = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()
                 if k in ("host", "ok", "error", "total_s", "dead_s", "vip", "new")}
        print(f"  {t:7.2f} (+{t - prev if prev is not None else 0:5.2f}) {r['type']} {extra}")
        prev = t

if what == "transient":
    # health.jsonl logs on change only, so a (status, placed) record lasts until that replica's next record
    pre_n = pre_dur = post_n = 0
    durs = []
    for tag in sorted(os.path.basename(p)[:-len("_health.jsonl")] for p in glob.glob(f"{RAW}/*_health.jsonl")):
        d = load(tag)
        t0, t1 = d["ev"]["fault"]["ts"], d["ev"]["warm"]["ts"]
        by = {}
        for x in d["health"]:
            by.setdefault(x["replica"], []).append(x)
        for r, xs in by.items():
            for a, b in zip(xs, xs[1:]):
                if a["status"] == "healthy" and a["placed"] == M - 1:
                    dur = b["ts"] - a["ts"]
                    if a["ts"] < t0:
                        pre_n += 1
                        durs.append(dur)
    durs.sort()
    print(f"pre-fault healthy/7 episodes: {pre_n} over 80 runs x 5 replicas x ~10 s; "
          f"duration median {st.median(durs):.2f} s, p90 {durs[int(0.9 * len(durs))]:.2f}, max {durs[-1]:.2f}")

if what == "recovery":
    # health.jsonl is a change log; a placed=m-1 dip under 1 s while healthy is one mutation in flight
    def good_spans(xs, t_end):
        out = []
        for a, b in zip(xs, xs[1:] + [dict(ts=t_end)]):
            ok = a["status"] == "healthy" and (a["placed"] == M or (a["placed"] == M - 1 and b["ts"] - a["ts"] < 1.0))
            out.append((a["ts"], ok))
        return out

    for cfg in ("B3", "B4"):
        for sc in SC:
            rec, old, fromfault = [], [], []
            for i in range(10):
                d = load(f"{cfg}_{sc}_{i}")
                t_fault, t_clear_ev = d["ev"]["fault"]["ts"], d["ev"]["clear"]["ts"]
                t_clear = t_fault + 5 if sc == "restart" else t_clear_ev   # restart: DEAD back after 5 s
                t_end = t_clear_ev + 4 * 10 + 20
                aff = [0] if sc == "one_drop" else list(range(K))
                since = []
                for r in aff:
                    xs = [x for x in d["health"] if x["replica"] == r]
                    s = None
                    for ts, ok in good_spans(xs, t_end):
                        if ok and s is None:
                            s = ts
                        elif not ok:
                            s = None
                    since.append(max(s, t_clear) if s is not None else None)
                rec.append(max(since) - t_clear if None not in since else float("nan"))
            v = [x for x in rec if x == x]
            print(f"{cfg} {sc:9s} recovery (dips <1 s ignored): mean {st.mean(v):6.1f} s, median {st.median(v):6.1f}, "
                  f"range {min(v):.1f}-{max(v):.1f}, n={len(v)}")

if what == "b4wd":
    for cfg in ("B3", "B4"):
        tot_fail, tot_wd = Counter(), Counter()
        for i in range(10):
            d = load(f"{cfg}_one_drop_{i}")
            t0, t1 = d["ev"]["fault"]["ts"], d["ev"]["clear"]["ts"]
            for r in d["cost"]:
                if r.get("type") == "mutation" and not r.get("ok"):
                    tot_fail[(r["replica"], "hold" if r["ts"] < t1 else "after")] += 1
                if r.get("type") == "withdraw":
                    tot_wd[(r["replica"], "hold" if r["ts"] < t1 else "after")] += 1
        print(cfg, "failed mutations by (replica, phase):", dict(sorted(tot_fail.items())))
        print(cfg, "withdrawals by (replica, phase):", dict(sorted(tot_wd.items())))

if what == "misc":
    for cfg in ("B3", "B4"):
        ds, errs = [], Counter()
        for i in range(10):
            d = load(f"{cfg}_one_drop_{i}")
            t0, t1 = d["ev"]["fault"]["ts"], d["ev"]["clear"]["ts"]
            for r in d["cost"]:
                if r.get("type") == "mutation" and not r.get("ok") and t0 <= r["ts"] < t1:
                    ds.append(r.get("total_s") or 0)
                    errs[str(r.get("error", r.get("reason")))[:60]] += 1
        ds.sort()
        print(cfg, f"failed attempt duration median {st.median(ds):.3f} s, p10 {ds[len(ds)//10]:.3f}", errs.most_common(4))
    for cfg in ("B3", "B4"):
        for i in range(10):
            d = load(f"{cfg}_restart_{i}")
            t0 = d["ev"]["fault"]["ts"]
            wd = Counter((r["replica"], round(r["ts"] - t0)) for r in d["cost"] if r.get("type") == "withdraw")
            print(f"{cfg} restart {i}: withdraw (replica, t): {sorted(wd)}")
