#!/usr/bin/env python3
"""
Tables and figures from the newest result JSON of each cost experiment
(results/v2_cost/*.json) into documentation/V2_COST_RESULTS.md and
results/v2_cost/figures/. Missing experiments are listed, not invented.

  python3 experiments/cost_report.py [--results results/v2_cost] [--out documentation/V2_COST_RESULTS.md]
"""

import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cost_common import PROJECT_DIR  # noqa: E402

EXPERIMENTS = [
    ("e12_dead_endpoints_local", "E12 DEAD endpoint cost (localhost)"),
    ("e12_dead_endpoints_link", "E12 DEAD endpoint cost (one Mininet hop)"),
    ("e13_mutation_breakdown", "E13 Per-mutation cost breakdown"),
    ("e14_steady_state", "E14 Steady-state resource use"),
    ("e15_scaling", "E15 DEAD load model"),
    ("e15_capacity_1inst", "E15 DEAD capacity, one instance"),
    ("e15_capacity_2inst", "E15 DEAD capacity, two instances"),
    ("e16_membership", "E16 Cold start and membership churn"),
    ("e17_client", "E17 Data-plane and client cost"),
    ("e18_failure", "E18 Failure-path cost"),
    ("e19_s2_network_coordinated", "E19 Network-layer coordinated S2"),
]


def newest(results, name):
    files = sorted(glob.glob(os.path.join(results, f"{name}_2*.json")))
    return files[-1] if files else None


def ci(x, fmt="{:.2f}"):
    if not isinstance(x, dict) or x.get("mean") is None:
        return "n/a"
    if x.get("n", 0) < 2 or x["lo"] == x["hi"]:
        return fmt.format(x["mean"])
    return f"{fmt.format(x['mean'])} [{fmt.format(x['lo'])}, {fmt.format(x['hi'])}]"


def table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def r_e12(d, figs):
    rows = [(c["endpoint"], c["concurrency"], ci(c["p50_ms"]), ci(c["p99_ms"]), ci(c["throughput_rps"], "{:.0f}"),
             ci(c["dead_cpu_us_per_req"], "{:.0f}"), c["errors"]) for c in d["cells"]]
    md = table(["Endpoint", "Conc.", "p50 ms", "p99 ms", "req/s", "DEAD CPU us/req", "Errors"], rows)
    if d.get("emn"):
        e = d["emn"]
        md += (f"\n\nEMN: {ci(e['emn_us'])} us per 32-byte draw; os.urandom(32): {ci(e['urandom_us'])} us "
               f"(ratio {ci(e['ratio'], '{:.1f}')}x).")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(6.5, 4), constrained_layout=True)
        for c in d["cells"]:
            if c.get("raw_ms"):
                xs = sorted(c["raw_ms"])
                ax.plot(xs, [(i + 1) / len(xs) for i in range(len(xs))], label=c["endpoint"])
        ax.set_xscale("log")
        ax.set_xlabel("Latency (ms)")
        ax.set_ylabel("Cumulative probability")
        ax.legend(fontsize=8)
        path = os.path.join(figs, f"fig_v2_dead_latency_cdf_{d['where']}.pdf")
        fig.savefig(path)
        fig.savefig(path.replace(".pdf", ".png"), dpi=200)
        plt.close(fig)
        md += f"\n\nFigure: `{os.path.relpath(path, PROJECT_DIR)}`"
    except ImportError:
        pass
    return md


def r_e13(d, figs):
    rows = []
    for c in d["cells"]:
        rows.append((c["config"], f"{c['interval_s']:g}", ci(c["total_s_median_ms"]), ci(c["local_s_median_ms"]),
                     ci(c["dead_s_median_ms"]), ci(c["flowmod_send_s_median_ms"]), ci(c["barrier_s_median_ms"]),
                     ci(c["state_write_s_median_ms"]), ci(c["ctl_cpu_ms_per_mut"]), ci(c["dead_cpu_ms_per_mut"])))
    md = table(["Config", "I s", "total", "local", "DEAD", "flow-mod send", "barrier", "state write",
                "ctl CPU ms/mut", "DEAD CPU ms/mut"], rows)
    md += "\n\nStage columns are medians in ms (95% t-interval across runs)."
    ov = {o["meter"]: o["ctl_cpu_ms_per_mut"]["mean"] for o in d.get("overhead", [])}
    if ov.get(True) and ov.get(False):
        md += f" Cost meter overhead: {100 * (ov[True] - ov[False]) / ov[False]:+.1f}% controller CPU per mutation."
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        stages = {"local_s": "local", "dead_s": "DEAD", "flowmod_send_s": "flow-mod send",
                  "barrier_s": "barrier (outside sync path)", "state_write_s": "state write"}
        cells = [c for c in d["cells"] if c["interval_s"] == max(x["interval_s"] for x in d["cells"])]
        fig, ax = plt.subplots(figsize=(6, 3.5), constrained_layout=True)
        bottom = [0.0] * len(cells)
        for st in stages:
            vals = [c[f"{st}_median_ms"]["mean"] or 0 for c in cells]
            # barrier isn't on the synchronous path, so hatch it to set it apart
            ax.bar([c["config"] for c in cells], vals, bottom=bottom, label=stages[st],
                   hatch="///" if st == "barrier_s" else None, edgecolor="white" if st == "barrier_s" else None)
            bottom = [b + v for b, v in zip(bottom, vals)]
        ax.set_ylabel("Median ms per mutation")
        ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1))
        path = os.path.join(figs, "fig_v2_mutation_breakdown.pdf")
        fig.savefig(path)
        fig.savefig(path.replace(".pdf", ".png"), dpi=200)
        plt.close(fig)
        md += f"\n\nFigure: `{os.path.relpath(path, PROJECT_DIR)}`"
    except ImportError:
        pass
    return md


def r_e14(d, figs):
    rows = [(c["config"], ci(c["replicas_cpu_core_s_per_h"], "{:.1f}"), ci(c["dead_cpu_core_s_per_h"], "{:.1f}"),
             ci(c["ovs_cpu_core_s_per_h"], "{:.1f}"), ci(c["replicas_rss_mb"], "{:.0f}"), ci(c["dead_rss_mb"], "{:.0f}"),
             ci(c["dead_rps"]), ci(c["of_tx_per_s"]), ci(c["flows_mean"], "{:.0f}"), ci(c["probe_ok"], "{:.3f}"))
            for c in d["cells"]]
    md = table(["Config", "ctl core-s/h", "DEAD core-s/h", "OVS core-s/h", "ctl RSS MB", "DEAD RSS MB",
                "DEAD req/s", "OF tx/s", "flows", "probe ok"], rows)
    if d.get("controller_overhead_core_s_per_h_vs_B1"):
        md += "\n\nController overhead against B1 (core-s/h): " + ", ".join(
            f"{k} {v:+.1f}" for k, v in d["controller_overhead_core_s_per_h_vs_B1"].items())
    if any(c.get("probe_misdelivered") for c in d["cells"]):
        md += "\n\nProbes answered by the wrong backend: " + ", ".join(
            f"{c['config']} {ci(c['probe_misdelivered'], '{:.4f}')}" for c in d["cells"])
    else:
        md += ("\n\nprobe ok counts an answer from any backend, so it includes misdelivery. This run predates the "
               "misdelivery count; `documentation/V2_COST_CHECKS.md` gives it from the raw probes "
               "(B0 to B2 about 5 to 6%, B3 and B4 0).")
    return md


def r_e15s(d, figs):
    rows = [(c["config"], c["k"], c["m"], f"{c['interval_s']:g}", ci(c["mutations_per_s"]), ci(c["dead_rps"]),
             ci(c["dead_cpu_core_s_per_h"], "{:.1f}")) for c in d["cells"] if "k" in c]
    md = table(["Config", "k", "m", "I s", "mut/s", "DEAD req/s", "DEAD core-s/h"], rows)
    for c in d["cells"]:
        if c.get("model"):
            mdl = c["model"]
            md += (f"\n\n{c['config']}: {mdl['a_req_per_mutation']:.2f} requests per host mutation + "
                   f"{mdl['b_req_per_replica_s']:.2f} per replica-second (R^2 {mdl['r2']:.3f}).")
    return md


def r_e15c(d, figs):
    rows = [(s["hosts"], s["replicas"], f"{s['mutations_per_s']:.0f}", f"{sum(s['offered'].values()):.0f}",
             ci(s["achieved_rps"], "{:.0f}"), ci(s["p50_ms"], "{:.1f}"), ci(s["p99_ms"], "{:.1f}"),
             "yes" if s["sustained"] else "no") for s in sorted(d["steps"], key=lambda s: s["hosts"])]
    md = table(["Hosts", "Replicas", "mut/s", "offered req/s", "achieved req/s", "p50 ms", "p99 ms", "Sustained"], rows)
    md += (f"\n\nKnee: {d.get('knee_hosts')} hosts ({d.get('knee_mutations_per_s') or 0:.0f} mutations/s) at "
           f"I = {d['interval_s']:g} s, m = {d['m']}, {d['instances']} instance(s).")
    return md


def r_e16(d, figs):
    rows = [(c["config"], ci(c["init_s"], "{:.3f}"), ci(c["to_placed_s"]), ci(c["to_connected_s"]),
             ci(c["to_first_mutation_s"]), ci(c["key_batch_bytes"], "{:.0f}")) for c in d["cold_start"]]
    md = table(["Config", "init s", "launch to placed s", "launch to connected s", "to first mutation s",
                "W=120 key batch bytes"], rows)
    if d.get("churn_summary"):
        rows = [(k, ci(v["time_to_done_s"]), ci(v["probe_fail_frac"], "{:.3f}"), ci(v["flows_delta"], "{:.0f}"))
                for k, v in d["churn_summary"].items()]
        md += "\n\n" + table(["Event", "time to done s", "probe failure fraction", "flow-table change"], rows)
    return md


def r_e17(d, figs):
    rows = [(c["config"], ci(c["packet_in_per_mut"]), ci(c["flow_install_per_mut"]), ci(c["flow_churn_per_s"]),
             ci(c["first_ms_median"]),
             f"{c['first_slow']}/{c['first_attempts']}" if "first_slow" in c else "n/a",
             ci(c["steady_ms_median"]), ci(c["always_fail"], "{:.4f}"),
             ci(c["ttl_fail"], "{:.4f}"), ci(c["resolutions_per_host_hour"], "{:.0f}"),
             ci(c["disruptions_per_host_hour"], "{:.1f}"), ci(c["outage_s_median"]), ci(c["dns_cpu_ms_per_1000"]))
            for c in d["cells"]]
    return table(["Config", "pkt-in/mut", "installs/mut", "flow churn/s", "first req ms",
                  "first slow/failed", "steady ms",
                  "fail (resolve)", "fail (TTL cache)", "resolutions/host-h", "disruptions/host-h",
                  "outage s", "DNS CPU ms/1000"], rows)


def r_e18(d, figs):
    # Summaries before 2026-11-03 have only the fleet-wide unserved fraction.
    aff = lambda c: ci(c["unserved_frac_affected"], "{:.4f}") if "unserved_frac_affected" in c else "n/a"

    def withdraw(c):
        # The mean is over the runs that withdrew at all, so say how many did.
        k, n = c["withdraw_s"].get("n", 0), len(c.get("runs", []))
        if not k:
            return "none"
        return ci(c["withdraw_s"]) + (f" ({k} of {n} runs)" if k < n else "")

    rows = [(c["config"], c["scenario"], ci(c["signal_s"]), withdraw(c), aff(c),
             ci(c["unserved_frac"], "{:.4f}"), ci(c["probe_fail_frac"], "{:.4f}"),
             ci(c["failed_mutations"], "{:.0f}"), ci(c["recovery_s"]), ci(c["dup_samples"], "{:.0f}"))
            for c in d["cells"]]
    md = table(["Config", "Scenario", "signal s", "withdraw s", "unserved (affected)", "unserved (fleet)",
                "probe fail (affected)", "failed attempts", "recovery s", "dup samples"], rows)
    md += ("\n\nwithdraw s: time from the fault to the first host an affected replica withdraws by lane safety, "
           "averaged over the runs with a withdrawal. Under one_drop and all_drop the affected hosts are withdrawn "
           "once their addresses can no longer be shown safe without DEAD. Under restart and degraded a withdrawal is a single host whose address left its lane "
           "at an epoch boundary and whose next mutation did not complete in time (DEAD down, or a lost packet), "
           "so the time depends on the fault's epoch phase, not on the fault.")
    if d.get("recomputed_from"):
        md += "\n\nRecomputed from " + ", ".join(f"`{os.path.relpath(p, PROJECT_DIR)}`" for p in d["recomputed_from"])
        md += "; each cell from the last folder that has it."
    return md


def r_e19(d, figs):
    rows = [(c["n"], c["config"], ci(c["collision_pct"]), c["logical_expectation_pct"],
             "yes" if c["within_interval_of_logical"] else "no", ci(c["misdelivery_pct"]),
             ci(c["misdelivery_in_collision_pct"]), ci(c["misdelivery_outside_collision_pct"]))
            for c in d["cells"]]
    return table(["n", "Config", "collision % (state)", "logical %", "within CI", "misdelivery %",
                  "misdelivery in collision %", "outside collision %"], rows)


RENDER = {"e12_dead_endpoints_local": r_e12, "e12_dead_endpoints_link": r_e12,
          "e13_mutation_breakdown": r_e13, "e14_steady_state": r_e14, "e15_scaling": r_e15s,
          "e15_capacity_1inst": r_e15c, "e15_capacity_2inst": r_e15c, "e16_membership": r_e16,
          "e17_client": r_e17, "e18_failure": r_e18, "e19_s2_network_coordinated": r_e19}


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--results", default=os.path.join(PROJECT_DIR, "results", "v2_cost"))
    p.add_argument("--out", default=os.path.join(PROJECT_DIR, "documentation", "V2_COST_RESULTS.md"))
    args = p.parse_args()
    figs = os.path.join(args.results, "figures")
    os.makedirs(figs, exist_ok=True)
    parts = ["# DEAD v2.0 cost results (generated)", "",
             f"Generated by `experiments/cost_report.py` from `{os.path.relpath(args.results, PROJECT_DIR)}`. "
             "Do not edit by hand; rerun the script. Intervals are 95% t-intervals across runs.", ""]
    missing = []
    for name, title in EXPERIMENTS:
        path = newest(args.results, name)
        if not path:
            missing.append(title)
            continue
        with open(path) as f:
            d = json.load(f)
        hw = d.get("hardware", {})
        parts += [f"## {title}", "",
                  f"Source: `{os.path.relpath(path, PROJECT_DIR)}`. Machine: {hw.get('cpu_model')}, "
                  f"{hw.get('logical_cpus')} CPUs, {hw.get('virtualisation') or 'unknown virtualisation'}.", "",
                  RENDER[name](d, figs), ""]
    if missing:
        parts += ["## Not yet run", ""] + [f"- {t}" for t in missing] + [""]
    with open(args.out, "w") as f:
        f.write("\n".join(parts))
    print(f"wrote {args.out} ({len(EXPERIMENTS) - len(missing)} experiments, {len(missing)} missing)")


if __name__ == "__main__":
    main()
