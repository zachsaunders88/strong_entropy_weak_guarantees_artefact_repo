"""Shared pieces of the DEAD v2.0 cost experiments (E12 to E19)."""

import glob
import hashlib
import json
import math
import os
import secrets
import statistics
import sys
import time
from datetime import datetime, timezone

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)


def _add_invoking_user_site():
    """Under sudo, also import from the invoking user's site-packages (make install puts psutil,
    requests and os-ken there, as for the v1.1 experiments)."""
    user = os.environ.get("SUDO_USER")
    if not user or os.geteuid() != 0:
        return
    import subprocess
    try:
        site = subprocess.check_output(["sudo", "-u", user, sys.executable, "-m", "site", "--user-site"],
                                       text=True).strip()
    except Exception:
        return
    if site and os.path.isdir(site) and site not in sys.path:
        sys.path.append(site)


_add_invoking_user_site()

from shared.experiment_utils import get_hardware_metadata, get_reproducibility_metadata  # noqa: E402

# OFRHM_COST_RESULTS redirects output (make run-v2-smoke writes to results/v2_cost/smoke).
RESULTS_DIR = os.environ.get("OFRHM_COST_RESULTS") or os.path.join(PROJECT_DIR, "results", "v2_cost")

# 95% two-sided t quantiles by degrees of freedom (scipy-free).
_T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306,
        9: 2.262, 10: 2.228, 12: 2.179, 15: 2.131, 20: 2.086, 30: 2.042}


def t95(df: int) -> float:
    if df in _T95:
        return _T95[df]
    if df > 30:
        return 1.96
    lower = max(k for k in _T95 if k < df)
    return _T95[lower]


def t_interval(values):
    """Mean and 95% t-interval across runs (as E1 to E11)."""
    vals = [v for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))]
    if not vals:
        return dict(mean=None, lo=None, hi=None, n=0)
    m = statistics.fmean(vals)
    if len(vals) < 2:
        return dict(mean=m, lo=m, hi=m, n=len(vals))
    half = t95(len(vals) - 1) * statistics.stdev(vals) / math.sqrt(len(vals))
    return dict(mean=m, lo=m - half, hi=m + half, n=len(vals))


def pctl(values, p):
    vals = sorted(values)
    if not vals:
        return None
    k = (len(vals) - 1) * p / 100
    f, c = math.floor(k), math.ceil(k)
    return vals[f] if f == c else vals[f] + (vals[c] - vals[f]) * (k - f)


def read_jsonl(path):
    out = []
    if not os.path.exists(path):
        return out
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass                  # a line cut by a kill
    return out


def timestamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def write_result(name: str, data: dict) -> str:
    os.makedirs(RESULTS_DIR, exist_ok=True)
    path = os.path.join(RESULTS_DIR, f"{name}_{timestamp()}.json")
    # data may override the machine blocks (a summary recomputed elsewhere keeps the testbed's).
    data = {**dict(experiment=name, reproducibility=get_reproducibility_metadata(),
                   hardware=get_hardware_metadata()), **data}
    with open(path, "w") as f:
        json.dump(data, f, indent=2, default=str)
    print(f"\nResults: {path}")
    return path


def run_dir(name: str) -> str:
    d = os.path.join(RESULTS_DIR, "raw", f"{name}_{timestamp()}")
    os.makedirs(d, exist_ok=True)
    os.chmod(d, 0o777)                    # replicas run as the invoking user
    return d


# ---------------------------------------------------------------------------
# Resuming an experiment split over several sittings
# ---------------------------------------------------------------------------

PAUSED = 75                               # exit status: stopped between runs, rerun to resume
FREEZE_S = 60                             # wall clock this far past the monotonic one: the VM was frozen


class Checkpoint:
    """Finished runs of one experiment, so it can stop between runs and carry on later.

    Keyed by the experiment's name and arguments: rerunning the same command
    reuses its raw directory and skips the runs already done. Before each run it
    exits with PAUSED if a STOP file is in the results directory, or if the run
    would not finish by OFRHM_STOP_AT (Unix seconds). A run's expected length is
    the longest seen so far of its kind plus 10%, or `est_s` before the first.

    A run during which the wall clock moved more than FREEZE_S past the
    monotonic clock spanned a VM freeze (host asleep): its result is thrown
    away, its raw files (named `<key>_*`, appended to) moved to
    `invalid_vm_freeze/`, and it runs again.
    """

    def __init__(self, name, args):
        self.name = name
        params = dict(vars(args))
        digest = hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:10]
        self.path = os.path.join(RESULTS_DIR, "raw", f"{name}_{digest}.ckpt.json")
        if os.path.exists(self.path):
            with open(self.path) as f:
                self.state = json.load(f)
            print(f"Resuming {name}: {len(self.state['done'])} runs done ({self.path})")
        else:
            self.state = dict(args=params, raw_dir=None, done={}, sessions=[])
        self.state["sessions"].append(time.time())

    @property
    def raw(self):
        if not self.state["raw_dir"]:
            self.state["raw_dir"] = run_dir(self.name)
            self._save()
        return self.state["raw_dir"]

    def run(self, key, fn, est_s, kind="run"):
        done = self.state["done"]
        if key in done:
            return done[key]["result"]
        stop_file = os.path.join(RESULTS_DIR, "STOP")
        stop_at = float(os.environ.get("OFRHM_STOP_AT") or "inf")
        seen = [d["s"] for d in done.values() if d["kind"] == kind]
        need = 1.1 * max(seen) if seen else est_s
        while True:
            if os.path.exists(stop_file) or time.time() + need > stop_at:
                why = "STOP file" if os.path.exists(stop_file) else f"next run needs about {need / 60:.0f} min"
                print(f"\nPaused {self.name} before {key} ({why}); {len(done)} runs done. "
                      f"Rerun the same command to resume.", flush=True)
                sys.exit(PAUSED)
            t0, m0 = time.time(), time.monotonic()
            # Round-trip through JSON so a fresh result and a resumed one look the same.
            result = json.loads(json.dumps(fn(), default=str))
            s = time.time() - t0
            lost = s - (time.monotonic() - m0)
            if lost <= FREEZE_S:
                break
            self._set_aside(key, t0, s, lost)
        done[key] = dict(result=result, kind=kind, ts=t0, s=s,
                         session=len(self.state["sessions"]) - 1)
        self._save()
        print(f"  [{self.name}] {key} done in {done[key]['s'] / 60:.1f} min ({len(done)} runs done)", flush=True)
        return result

    def meta(self):
        """For the summary: when each sitting began and which sitting ran each run."""
        return dict(sessions=self.state["sessions"],
                    runs={k: dict(ts=d["ts"], s=d["s"], session=d["session"])
                          for k, d in self.state["done"].items()})

    def finish(self, result_path):
        """After write_result: set the checkpoint aside, so the same command starts afresh."""
        self.state["result"] = result_path
        self._save()
        os.replace(self.path, self.path.replace(".ckpt.json", ".ckpt.done.json"))

    def _set_aside(self, key, t0, s, lost):
        """A run that spanned a VM freeze: record it, move its raw files aside."""
        moved = []
        if self.state["raw_dir"]:
            bad = os.path.join(self.state["raw_dir"], "invalid_vm_freeze", f"{key}_{int(t0)}")
            for f in sorted(glob.glob(os.path.join(self.state["raw_dir"], f"{key}_*"))):
                os.makedirs(bad, exist_ok=True)
                os.replace(f, os.path.join(bad, os.path.basename(f)))
                moved.append(os.path.basename(f))
        self.state.setdefault("invalidated", {}).setdefault(key, []).append(
            dict(ts=t0, s=s, lost_s=lost, moved=moved))
        self._save()
        print(f"  [{self.name}] {key} discarded: the clock jumped {lost / 60:.0f} min during it "
              f"(VM frozen?); running it again", flush=True)

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.state, f, default=str)
        os.replace(tmp, self.path)


def new_secret() -> str:
    return secrets.token_hex(32)


# ---------------------------------------------------------------------------
# Configurations B0 to B4 (plan Section 4)
# ---------------------------------------------------------------------------

CONFIGS = ("B0", "B1", "B2", "B3", "B4")


def config_env(name: str, interval_s: float, lanes: int = None) -> dict:
    """Replica environment for one configuration (Testbed adds the rest)."""
    base = dict(OFRHM_MUTATION_INTERVAL=interval_s, OFRHM_EPOCH_LENGTH=interval_s,
                OFRHM_REUSE_TIMEOUT=int(round(2 * interval_s)))       # T = 2
    if name == "B0":
        base.update(OFRHM_ENTROPY_PROVIDER="csprng", OFRHM_COORDINATION_MODE="none",
                    OFRHM_MUTATION_OFF=1)
    elif name == "B1":
        base.update(OFRHM_ENTROPY_PROVIDER="csprng", OFRHM_COORDINATION_MODE="none")
    elif name == "B2":
        base.update(OFRHM_ENTROPY_PROVIDER="dead", OFRHM_COORDINATION_MODE="slot",
                    OFRHM_MUTATION_JITTER=0)
    elif name == "B3":
        base.update(OFRHM_ENTROPY_PROVIDER="dead", OFRHM_COORDINATION_MODE="lanes")
    elif name == "B4":
        base.update(OFRHM_ENTROPY_PROVIDER="dead", OFRHM_COORDINATION_MODE="lanes",
                    OFRHM_LANE_ASSIGNMENT="lease")
    else:
        raise ValueError(name)
    if lanes is not None:
        base["OFRHM_FLEET_SIZE"] = lanes
    return base


def dead_env(interval_s: float, secret: str = None, lease_ttl_s: float = None) -> dict:
    # Every run starts DEAD fresh; without DEAD_LEASE_FRESH it would assume a
    # restart and refuse new leases for one TTL (leases.py).
    env = dict(DEAD_EPOCH_LENGTH_S=interval_s, DEAD_EPOCH_SECRET=secret or new_secret(),
               DEAD_LEASE_FRESH="1")
    if lease_ttl_s is not None:
        env["DEAD_LEASE_TTL_S"] = lease_ttl_s
    return env


# ---------------------------------------------------------------------------
# Cost-meter records
# ---------------------------------------------------------------------------

def mutation_stats(recs):
    """Per-stage median and p99 (ms) over ok mutation records, with barrier RTT joined by seq."""
    muts = [r for r in recs if r.get("type") == "mutation" and r.get("ok")]
    barriers = {}
    for r in recs:
        if r.get("type") == "barrier" and r.get("seq") is not None:
            barriers.setdefault((r.get("replica"), r["seq"]), []).append(r["rtt_s"])
    stages = dict(local_s=[], dead_s=[], flowmod_send_s=[], state_write_s=[], network_s=[],
                  total_s=[], barrier_s=[], dead_calls=[])
    for m in muts:
        for k in stages:
            if k == "barrier_s":
                rtts = barriers.get((m.get("replica"), m.get("seq")))
                if rtts:
                    stages[k].append(max(rtts))
            elif k in m:
                stages[k].append(m[k])
    out = dict(mutations=len(muts),
               failed=sum(1 for r in recs if r.get("type") == "mutation" and not r.get("ok")))
    for k, v in stages.items():
        scale = 1 if k == "dead_calls" else 1000
        out[k] = dict(median=pctl([x * scale for x in v], 50), p99=pctl([x * scale for x in v], 99),
                      mean=statistics.fmean(v) * scale if v else None, n=len(v))
    return out


def counter_delta(recs, t0=None, t1=None):
    """Counters at the last dump in [t0, t1] minus the first, summed over replicas."""
    by_rep = {}
    for r in recs:
        if r.get("type") != "counters":
            continue
        if (t0 is not None and r["ts"] < t0) or (t1 is not None and r["ts"] > t1):
            continue
        by_rep.setdefault(r.get("replica"), []).append(r)
    total = {}
    for dumps in by_rep.values():
        first, last = dumps[0]["counters"], dumps[-1]["counters"]
        for k, v in last.items():
            total[k] = total.get(k, 0) + v - first.get(k, 0)
    return total
