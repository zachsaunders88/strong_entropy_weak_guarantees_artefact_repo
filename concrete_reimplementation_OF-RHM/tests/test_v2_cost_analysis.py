"""Analysis helpers of the cost experiments, on synthetic records (no Mininet)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "experiments"))

from cost_common import config_env, counter_delta, mutation_stats, pctl, t_interval  # noqa: E402


def test_t_interval_and_pctl():
    ti = t_interval([1.0, 2.0, 3.0])
    assert ti["mean"] == 2.0 and ti["lo"] < 2.0 < ti["hi"] and ti["n"] == 3
    assert t_interval([None, 5.0])["mean"] == 5.0
    assert pctl([1, 2, 3, 4], 50) == 2.5


def test_mutation_stats_joins_barriers_by_seq():
    recs = [dict(type="mutation", ok=True, replica=0, seq=1, local_s=0.001, dead_s=0.002,
                 flowmod_send_s=0.0005, state_write_s=0.0003, network_s=0.001, total_s=0.004, dead_calls=2),
            dict(type="mutation", ok=False, replica=0),
            dict(type="barrier", replica=0, seq=1, rtt_s=0.003),
            dict(type="barrier", replica=0, seq=1, rtt_s=0.005)]
    st = mutation_stats(recs)
    assert st["mutations"] == 1 and st["failed"] == 1
    assert st["barrier_s"]["median"] == pytest.approx(5.0)       # slowest switch
    assert st["dead_calls"]["median"] == 2


def test_counter_delta_sums_replicas_within_window():
    recs = [dict(type="counters", ts=10, replica=0, counters={"dead:/entropy_int": 5}),
            dict(type="counters", ts=20, replica=0, counters={"dead:/entropy_int": 15}),
            dict(type="counters", ts=10, replica=1, counters={"dead:/entropy_int": 1}),
            dict(type="counters", ts=20, replica=1, counters={"dead:/entropy_int": 4, "withdraw": 1}),
            dict(type="counters", ts=99, replica=1, counters={"dead:/entropy_int": 100})]
    assert counter_delta(recs, 0, 30) == {"dead:/entropy_int": 13, "withdraw": 1}


def test_config_env_presets():
    assert config_env("B0", 30)["OFRHM_MUTATION_OFF"] == 1
    assert config_env("B2", 30)["OFRHM_MUTATION_JITTER"] == 0
    assert config_env("B4", 30, lanes=7)["OFRHM_LANE_ASSIGNMENT"] == "lease"
    assert config_env("B3", 2)["OFRHM_REUSE_TIMEOUT"] == 4
    with pytest.raises(ValueError):
        config_env("B9", 30)


def test_scaling_fit_recovers_coefficients():
    pytest.importorskip("psutil")
    from cost_e15_scaling import fit, pool_for
    pts = [(mr, k, 2.0 * mr + 1.4 * k) for mr in (0.5, 4, 20) for k in (1, 2, 5, 8)]
    model = fit(pts)
    assert model["a_req_per_mutation"] == pytest.approx(2.0)
    assert model["b_req_per_replica_s"] == pytest.approx(1.4)
    assert pool_for(8, 30) == "10.0.2.0/23" and pool_for(1, 1) == "10.0.1.0/24"


def test_capacity_rates_follow_the_mix():
    pytest.importorskip("psutil")
    from cost_e15_capacity import DEFAULT_MIX, rates_for
    rates, replicas, mut = rates_for(800, 8, 30.0, DEFAULT_MIX)
    assert replicas == 100
    assert mut == pytest.approx(800 / (30 * 1.125))
    assert rates["entropy_int"] == pytest.approx(2 * mut + 100 / 0.75)
    assert rates["epoch_keys"] == pytest.approx(100 / 30)


def test_client_analysis():
    pytest.importorskip("psutil")
    from cost_e17_client import analyse_always, analyse_long
    probe = [dict(ts=1, host="host-1", vip="a", ok=True, latency_ms=1, served_by="h1"),
             dict(ts=2, host="host-1", vip="b", ok=True, latency_ms=9, served_by="h1"),
             dict(ts=3, host="host-1", vip="b", ok=True, latency_ms=2, served_by="h2")]
    a = analyse_always(probe)
    assert a["first_n"] == 1 and a["first_ms_median"] == 9 and a["misdelivered"] == 1
    assert a["first_attempts"] == 1 and a["first_slow"] == 0
    # A lost first SYN: either the 1 s retransmission or the prober's timeout.
    slow = probe + [dict(ts=4, host="host-1", vip="c", ok=True, latency_ms=1004, served_by="h1"),
                    dict(ts=5, host="host-1", vip="d", ok=False, err="URLError", latency_ms=1000),
                    dict(ts=6, host="host-1", vip="d", ok=True, latency_ms=1, served_by="h1")]
    a = analyse_always(slow)
    assert a["first_attempts"] == 3 and a["first_slow"] == 2
    flows = [dict(event="disrupted"), dict(event="recovered", outage_s=2.0)]
    assert analyse_long(flows, 3600, 1)["disruptions_per_host_hour"] == 1


def test_health_recovery_needs_every_replica_to_stay_good():
    pytest.importorskip("psutil")
    from cost_e18_failure import HealthWatch
    w = HealthWatch.__new__(HealthWatch)
    w.log = [dict(ts=11, replica=0, status="healthy", placed=2),
             dict(ts=12, replica=1, status="degraded", placed=2),
             dict(ts=14, replica=1, status="healthy", placed=2),
             dict(ts=15, replica=0, status="healthy", placed=2)]
    assert w.recovered(10, [0, 1], 2) == 4
    assert w.first(10, lambda x: x["status"] != "healthy", [1]) == 2


def test_recovery_ignores_a_mutation_in_flight_but_not_a_real_gap():
    # health.jsonl is a change log; E18's restart recovery read about 235 s
    # because any sample with one host unplaced reset it.
    pytest.importorskip("psutil")
    from cost_e18_failure import recovered
    log = [dict(ts=5, replica=0, status="degraded", placed=2),
           dict(ts=12, replica=0, status="healthy", placed=2),
           dict(ts=50, replica=0, status="healthy", placed=1),      # 0.3 s: mid-mutation
           dict(ts=50.3, replica=0, status="healthy", placed=2)]
    assert recovered(log, 10, [0], 2, t_end=100) == 2
    gap = log + [dict(ts=60, replica=0, status="healthy", placed=1),
                 dict(ts=63, replica=0, status="healthy", placed=2)]
    assert recovered(sorted(gap, key=lambda x: x["ts"]), 10, [0], 2, t_end=100) == 53
    assert recovered(log + [dict(ts=90, replica=0, status="withdrawn", placed=0)], 10, [0], 2, t_end=100) is None


def test_sampler_counts_a_wrapped_process_once():
    # Services run as sudo -> sudo -u <user> -> python3 and all three match the
    # role pattern; the child's CPU must be counted once, not once per ancestor.
    pytest.importorskip("psutil")
    import subprocess
    import time
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
    from resource_sampler import _measure
    burn = "import time; t = time.process_time(); \nwhile time.process_time() - t < 0.3: pass\ntime.sleep(30)"
    wrapper = subprocess.Popen(["sh", "-c", f"{sys.executable} -c '{burn}'; true"])
    try:
        import psutil
        deadline = time.time() + 10
        while time.time() < deadline:
            kids = psutil.Process(wrapper.pid).children()
            if kids and kids[0].cpu_times().user + kids[0].cpu_times().system >= 0.3:
                break
            time.sleep(0.05)
        child = kids[0].pid
        alone, both = _measure([child]), _measure([wrapper.pid, child])
        assert both["procs"] == 2 and alone["procs"] == 1
        assert both["cpu_s"] == pytest.approx(alone["cpu_s"], abs=0.05)
        assert both["cpu_s"] < 1.5 * alone["cpu_s"]
    finally:
        for p in psutil.Process(wrapper.pid).children(recursive=True):
            p.kill()
        wrapper.kill()
        wrapper.wait()


def test_checkpoint_resumes_pauses_and_finishes(monkeypatch, tmp_path):
    import argparse
    import json

    import cost_common
    from cost_common import PAUSED, Checkpoint
    monkeypatch.setattr(cost_common, "RESULTS_DIR", str(tmp_path))
    monkeypatch.delenv("OFRHM_STOP_AT", raising=False)
    args = argparse.Namespace(runs=3, configs="B1,B3")
    calls = []

    def one(tag):
        calls.append(tag)
        return {"tag": tag, "by": {1: 2.0}}

    ck = Checkpoint("ex", args)
    first = ck.run("a", lambda: one("a"), est_s=1)
    assert first == {"tag": "a", "by": {"1": 2.0}}           # what a resumed run returns too
    raw = ck.raw
    assert os.path.isdir(raw)

    # Same arguments: resumes, skips the finished run, keeps the raw directory.
    ck = Checkpoint("ex", args)
    assert ck.run("a", lambda: one("again"), est_s=1) == first and calls == ["a"]
    assert ck.raw == raw

    # Different arguments: a separate checkpoint.
    assert Checkpoint("ex", argparse.Namespace(runs=4, configs="B1,B3")).state["done"] == {}

    # A run that would not finish before OFRHM_STOP_AT pauses before it starts:
    # by est_s before the first of its kind, then by the longest seen.
    import time
    monkeypatch.setenv("OFRHM_STOP_AT", str(time.time() + 60))
    with pytest.raises(SystemExit) as e:
        ck.run("b", lambda: one("b"), est_s=600, kind="long")
    assert e.value.code == PAUSED and calls == ["a"]
    ck.run("b", lambda: one("b"), est_s=600)                  # "run" kind: "a" took ~0 s
    ck.state["done"]["b"]["s"] = 120
    with pytest.raises(SystemExit):
        ck.run("b2", lambda: one("b2"), est_s=1)
    monkeypatch.delenv("OFRHM_STOP_AT")

    # A STOP file pauses at the next run.
    (tmp_path / "STOP").touch()
    with pytest.raises(SystemExit):
        ck.run("c", lambda: one("c"), est_s=1)
    (tmp_path / "STOP").unlink()

    ck = Checkpoint("ex", args)
    ck.run("c", lambda: one("c"), est_s=1)
    meta = ck.meta()
    assert len(meta["sessions"]) == 3 and [meta["runs"][k]["session"] for k in "abc"] == [0, 1, 2]
    ck.finish(str(tmp_path / "summary.json"))
    assert not os.path.exists(ck.path)
    done = json.load(open(ck.path.replace(".ckpt.json", ".ckpt.done.json")))
    assert done["result"].endswith("summary.json") and set(done["done"]) == {"a", "b", "c"}
    assert calls == ["a", "b", "c"]
    assert Checkpoint("ex", args).state["done"] == {}           # the same command starts afresh


def test_checkpoint_discards_a_run_that_spans_a_vm_freeze(monkeypatch, tmp_path):
    import argparse
    import time

    import cost_common
    from cost_common import Checkpoint
    monkeypatch.setattr(cost_common, "RESULTS_DIR", str(tmp_path))
    monkeypatch.delenv("OFRHM_STOP_AT", raising=False)
    ck = Checkpoint("ex", argparse.Namespace(runs=1))
    raw = ck.raw
    jump = [3600.0]                       # the first attempt: the wall clock jumps an hour
    real, offset = time.time, [0.0]
    monkeypatch.setattr(cost_common.time, "time", lambda: real() + offset[0])
    calls = []

    def one():
        calls.append(len(calls))
        with open(os.path.join(raw, "B4_0_events.jsonl"), "a") as f:
            f.write(f"attempt {len(calls)}\n")
        offset[0] += jump.pop() if jump else 0.0
        return {"n": len(calls)}

    assert ck.run("B4_0", one, est_s=1) == {"n": 2} and calls == [0, 1]
    assert open(os.path.join(raw, "B4_0_events.jsonl")).read() == "attempt 2\n"
    bad = ck.state["invalidated"]["B4_0"]
    assert len(bad) == 1 and bad[0]["lost_s"] > 3500 and bad[0]["moved"] == ["B4_0_events.jsonl"]
    aside = os.path.join(raw, "invalid_vm_freeze", f"B4_0_{int(bad[0]['ts'])}", "B4_0_events.jsonl")
    assert open(aside).read() == "attempt 1\n"
    assert ck.state["done"]["B4_0"]["s"] < 60

