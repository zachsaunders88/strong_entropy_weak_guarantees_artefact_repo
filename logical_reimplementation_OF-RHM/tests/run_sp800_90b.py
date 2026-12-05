#!/usr/bin/env python3
"""
EV-14: NIST SP 800-90B entropy estimation of DEAD's EMN output.

Sources (10 independent captures of 1,000,000 bytes each, the 800-90B minimum):
  dead_http   DEAD v2.0 as controllers consume it: /entropy over HTTP, with the
              reseeder running (controller.dead.server under uvicorn)
  emn         the EMN alone, in-process, no reseeding
  urandom     os.urandom, the reference

Tracks per capture (NIST's ea_iid and ea_non_iid, 8 bits per symbol):
  iid         permutation tests, and the IID estimate
  non_iid     initial entropy estimate (Section 3.1.3): every estimator, on the
              symbols and on the bitstring
  conditioned non-IID bitstring estimate h' for conditioned output (3.1.5.2);
              the EMN is HMAC-based, so this is the track its output belongs to

Restart test (3.1.4, ea_restart): 1,000 EMN instances, each freshly seeded from
the OS as DEAD is at start-up, give 1,000 bytes each; same for os.urandom.

The collision and compression estimators are known to underestimate entropy for
full-entropy sources (os.urandom scores about 0.94 and 0.89 bits per bit on them
at this sample size), so a low absolute value is not evidence against the EMN.
Every estimator is reported for the EMN and os.urandom side by side, with a 95%
t-interval of the per-capture difference; the comparison is the result, not
the suite minimum.

Needs the compiled NIST tool (github.com/usnistgov/SP800-90B_EntropyAssessment,
cpp/): --tool-dir or NIST90B_DIR. Linux: install libbz2, libdivsufsort, jsoncpp,
gmp, mpfr, openssl headers, then `make iid non_iid restart` in cpp/. macOS
(Apple clang, Homebrew libomp libdivsufsort jsoncpp gmp mpfr openssl@3):
  B=/opt/homebrew; make ARCH=arm CXX=clang++ \
    CXXFLAGS="-std=c++14 -O2 -Xpreprocessor -fopenmp -I$B/opt/libomp/include -I$B/include -I$B/opt/openssl@3/include" \
    LIB="-L$B/lib -L$B/opt/libomp/lib -L$B/opt/openssl@3/lib -lomp -lbz2 -lpthread -ldivsufsort -ldivsufsort64" \
    iid non_iid restart
Check the build against the tool's reference output first: ea_non_iid -v on
bin/rand8_short.bin must give H_original 6.636441 and H_bitstring 0.732612
(cpp/selftest/refdata/rand8_short.res).

  python3 tests/run_sp800_90b.py --tool-dir ~/SP800-90B_EntropyAssessment/cpp
"""

import argparse
import base64
import json
import math
import os
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

RESULTS_JSON = os.path.join(REPO_ROOT, "documentation", "results", "sp800_90b_emn.json")
SAMPLES = 1_000_000
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}

EST = re.compile(r"^\s*(?P<name>.+?) Test Estimate(?P<bit> \(bit string\))? = (?P<v>[\d.]+) / (?P<bits>\d) bit")
SUMMARY = re.compile(r"^(H_original|H_bitstring|h'|min\(H_original, \d X H_bitstring\)): (?P<v>[\d.]+)")
IID_MCV = re.compile(r"^(Literal|Bitstring) MCV Estimate: .*p_u = (?P<pu>[\d.e-]+)")


# ---------------------------------------------------------------------------
# capture
# ---------------------------------------------------------------------------

def capture_urandom(n):
    return os.urandom(n)


def capture_emn(n):
    from controller.dead.emn import EntropyMixingNetwork
    emn = EntropyMixingNetwork()
    out = bytearray()
    while len(out) < n:
        out += emn.next()
    return bytes(out[:n])


class DeadServer:
    def __enter__(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "controller.dead.server:app", "--host", "127.0.0.1",
             "--port", str(self.port), "--log-level", "warning"],
            cwd=REPO_ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        import requests
        self.session = requests.Session()
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                self.session.get(f"http://127.0.0.1:{self.port}/status", timeout=0.5)
                return self
            except Exception:
                time.sleep(0.2)
        self.proc.terminate()
        raise RuntimeError("DEAD did not start")

    def capture(self, n, chunk=4096):
        out = bytearray()
        while len(out) < n:
            r = self.session.get(f"http://127.0.0.1:{self.port}/entropy", params=dict(n=chunk), timeout=5)
            r.raise_for_status()
            out += base64.b64decode(r.json()["data"])
        return bytes(out[:n])

    def __exit__(self, *exc):
        self.proc.terminate()
        self.proc.wait(timeout=5)


# ---------------------------------------------------------------------------
# NIST tool
# ---------------------------------------------------------------------------

def run_tool(tool_dir, exe, args, path):
    """Run a NIST binary on a file in its own directory (it wants a relative path)."""
    d, f = os.path.split(path)
    proc = subprocess.run([os.path.join(tool_dir, exe)] + args[:-1] + [f] + args[-1:],
                          cwd=d, capture_output=True, text=True)
    return proc.stdout + proc.stderr


def parse_estimates(text):
    est, summary = {}, {}
    for line in text.splitlines():
        m = EST.match(line)
        if m:
            key = m["name"].strip() + (" [bitstring]" if m["bit"] else " [symbol]")
            est[key] = float(m["v"])
            continue
        m = SUMMARY.match(line.strip())
        if m:
            name = line.split(":")[0].strip()
            summary["min" if name.startswith("min(") else name] = float(m["v"])
    return est, summary


def parse_iid(text):
    out = dict(passed="** Passed IID permutation tests" in text,
               failed="** Failed IID permutation tests" in text)
    for line in text.splitlines():
        m = IID_MCV.match(line.strip())
        if m:
            p = float(m["pu"])
            out[f"mcv_{m.group(1).lower()}"] = -math.log2(p)
    _, summary = parse_estimates(text)
    out.update(summary)
    return out


def assess(tool_dir, data, workdir, tag):
    path = os.path.join(workdir, f"{tag}.bin")
    with open(path, "wb") as f:
        f.write(data)
    out = dict(sha256=__import__("hashlib").sha256(data).hexdigest())
    iid = run_tool(tool_dir, "ea_iid", ["-v", "8"], path)
    out["iid"] = parse_iid(iid)
    est, summary = parse_estimates(run_tool(tool_dir, "ea_non_iid", ["-i", "-v", "8"], path))
    out["non_iid"] = dict(estimators=est, **summary)
    est, summary = parse_estimates(run_tool(tool_dir, "ea_non_iid", ["-c", "-v", "8"], path))
    out["conditioned"] = dict(estimators=est, **summary)
    os.remove(path)
    return out


def restart_matrix(fresh, rows=1000, cols=1000):
    """Row i is the first `cols` bytes after the i-th fresh start."""
    return b"".join(fresh(cols) for _ in range(rows))


def run_restart(tool_dir, data, workdir, tag, h_i):
    """Sanity check and validation test (3.1.4.2-3); returns H_r, H_c and the verdict."""
    path = os.path.join(workdir, f"{tag}_restart.bin")
    with open(path, "wb") as f:
        f.write(data)
    proc = subprocess.run([os.path.join(tool_dir, "ea_restart"), "-n", "-v", os.path.basename(path), "8",
                           f"{h_i:.6f}"], cwd=workdir, capture_output=True, text=True)
    text = proc.stdout + proc.stderr
    os.remove(path)
    vals = {}
    for line in text.splitlines():
        m = re.match(r"^(H_r|H_c|H_I|min\(H_r, H_c, H_I\)): ([\d.]+)", line.strip())
        if m:
            vals["min" if m.group(1).startswith("min") else m.group(1)] = float(m.group(2))
    return dict(passed="Validation Test Passed" in text, sanity_failed="Sanity Check Failed" in text
                or "sanity check failed" in text.lower(), H_I_given=h_i, **vals)


# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------

def ti(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    m = statistics.fmean(vals)
    if len(vals) < 2:
        return dict(mean=m, lo=m, hi=m, n=1)
    h = T95.get(len(vals) - 1, 1.96) * statistics.stdev(vals) / math.sqrt(len(vals))
    return dict(mean=m, lo=m - h, hi=m + h, n=len(vals))


def summarise(captures, reference="urandom"):
    out = {}
    for source, runs in captures.items():
        s = dict(iid_pass=sum(r["iid"]["passed"] for r in runs), runs=len(runs))
        for track in ("non_iid", "conditioned"):
            keys = sorted({k for r in runs for k in r[track]["estimators"]})
            s[track] = {k: ti([r[track]["estimators"].get(k) for r in runs]) for k in keys}
            for k in ("H_original", "H_bitstring", "min", "h'"):
                vals = [r[track].get(k) for r in runs if k in r[track]]
                if vals:
                    s[track][k] = ti(vals)
        for k in ("H_original", "H_bitstring", "min", "mcv_literal", "mcv_bitstring"):
            vals = [r["iid"].get(k) for r in runs if k in r["iid"]]
            if vals:
                s.setdefault("iid", {})[k] = ti(vals)
        out[source] = s
    if reference in captures:
        ref = captures[reference]
        for source, runs in captures.items():
            if source == reference:
                continue
            diff = {}
            for track in ("non_iid", "conditioned"):
                keys = sorted({k for r in runs for k in r[track]["estimators"]})
                for k in keys + ["H_original", "H_bitstring", "min", "h'"]:
                    a = [r[track]["estimators"].get(k, r[track].get(k)) for r in runs]
                    b = [r[track]["estimators"].get(k, r[track].get(k)) for r in ref]
                    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
                    if pairs:
                        d = ti([x - y for x, y in pairs])
                        d["indistinguishable"] = d["lo"] <= 0 <= d["hi"]
                        diff[f"{track}:{k}"] = d
            out[source]["minus_" + reference] = diff
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--tool-dir", default=os.environ.get("NIST90B_DIR"))
    p.add_argument("--runs", type=int, default=10)
    p.add_argument("--samples", type=int, default=SAMPLES)
    p.add_argument("--sources", default="dead_http,emn,urandom")
    p.add_argument("--skip-restart", action="store_true")
    p.add_argument("--restart-runs", type=int, default=10)
    p.add_argument("--out", default=RESULTS_JSON)
    args = p.parse_args()
    if not args.tool_dir or not os.path.exists(os.path.join(args.tool_dir, "ea_non_iid")):
        raise SystemExit("Need --tool-dir pointing at the compiled NIST cpp/ directory")
    sources = args.sources.split(",")
    work = tempfile.mkdtemp(prefix="sp80090b_")
    captures = {s: [] for s in sources}
    started = time.time()
    server = DeadServer().__enter__() if "dead_http" in sources else None
    try:
        for i in range(args.runs):
            for s in sources:
                data = (server.capture(args.samples) if s == "dead_http"
                        else capture_emn(args.samples) if s == "emn" else capture_urandom(args.samples))
                r = assess(args.tool_dir, data, work, f"{s}_{i}")
                captures[s].append(r)
                print(f"run {i} {s}: IID {'pass' if r['iid']['passed'] else 'FAIL'}, "
                      f"H_original {r['non_iid'].get('H_original')}, H_bitstring {r['non_iid'].get('H_bitstring')}, "
                      f"h' {r['conditioned'].get(chr(104) + chr(39))}", flush=True)
    finally:
        if server:
            server.__exit__()
    summary = summarise(captures)
    restart = {}
    if not args.skip_restart:
        from controller.dead.emn import EntropyMixingNetwork

        def fresh_emn(n):
            e = EntropyMixingNetwork()
            out = bytearray()
            while len(out) < n:
                out += e.next()
            return bytes(out[:n])

        for name, fresh in (("emn", fresh_emn), ("urandom", os.urandom)):
            h_i = summary.get(name, summary.get("emn", {})).get("non_iid", {}).get("min") or {}
            h_i = h_i.get("mean", 7.0) if isinstance(h_i, dict) else 7.0
            reps = [run_restart(args.tool_dir, restart_matrix(fresh), work, f"{name}_{i}", h_i)
                    for i in range(args.restart_runs)]
            restart[name] = dict(runs=reps, passed=sum(r["passed"] for r in reps), of=len(reps),
                                 H_r=ti([r.get("H_r") for r in reps]), H_c=ti([r.get("H_c") for r in reps]),
                                 H_I=h_i)
            print(f"restart {name} (H_I {h_i:.3f}): {restart[name]['passed']}/{len(reps)} passed, "
                  f"H_r {restart[name]['H_r']['mean']:.3f}, H_c {restart[name]['H_c']['mean']:.3f}")
        if "emn" in restart and "urandom" in restart:
            for key in ("H_r", "H_c"):
                d = ti([a.get(key) - b.get(key) for a, b in zip(restart["emn"]["runs"], restart["urandom"]["runs"])])
                d["indistinguishable"] = d["lo"] <= 0 <= d["hi"]
                restart["emn"][f"{key}_minus_urandom"] = d
    os.rmdir(work)
    tool_rev = subprocess.run(["git", "-C", args.tool_dir, "log", "-1", "--format=%H"],
                              capture_output=True, text=True).stdout.strip()
    data = dict(meta=dict(runs=args.runs, samples=args.samples, bits_per_symbol=8, tool_commit=tool_rev,
                          elapsed_s=round(time.time() - started, 1), python=sys.version.split()[0]),
                summary=summary, restart=restart, captures=captures)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(data, f, indent=1)
    print(f"Results written to {os.path.relpath(args.out)}")


if __name__ == "__main__":
    main()
