# E8: S5 fault-to-signal latency (DEAD v2.0)

**Date:** 2026-10-15, final code. **Commands:** `python3 tests/s5_signal_latency.py --trials 50 --clone-runs 10`
(deployed per-host scheduler) and the same with `--shared-poll` (Python 3.14, macOS, one host).
**Data:** `s5_signal_latency.json`, `s5_signal_latency_shared_poll.json`.

S5's earlier metric was binary (the operator sees the failure or not). With
the DEAD v2.0 signal paths in place (fail-over records, fingerprint checks,
DEAD `/health`), every fault has a signal, so we measured how long each
takes to show.

## Protocol

Live faults: real DEAD subprocesses and a real `MutationScheduler` thread (two
hosts, mutation interval I = 2 s, DEAD epoch length L = 2 s). The headline run
uses the scheduler as deployed after the improvement plan: per-host firing with
R = I/4, waking at the next due host or after U[0.5, 1.0] s drawn from DEAD.
A second run (`--shared-poll`) uses the legacy scheduler, which polls every
U[1.0, 1.5] s. The fault is injected 2 to 6 s after start, at a random phase
against the scheduler. The controller's `DeadHealth.status` is polled every
10 ms, and the latency is the time until it leaves `healthy`. 50 trials per
fault, run 8 at a time against shared DEAD instances.

| Fault | Injection | Signal |
|---|---|---|
| unreachable, refused | provider pointed at a closed port | wake-delay fail-over or allocation failure |
| unreachable, blackhole | provider pointed at a socket that never answers | same, after request timeouts |
| reseeder dead | DEAD started with `DEAD_TEST_KILL_RESEEDER_AFTER=n`, n in 10..30; latency from the last successful reseed | DEAD `dead_health` field turns degraded; controller records `dead_reseed` |
| secret changed | provider switched to a DEAD with another secret (static lanes, n = 254, lane 0 of 3) | key-source change, allocation refused, hosts withdrawn |

Analytic bounds. The scheduler calls DEAD at every wake (the wake delay in
per-host mode, the poll jitter in shared-poll mode), and a wake that mutates
calls `choice()` first, with a 1.0 s timeout.

| Fault | Per-host bound | Shared-poll bound |
|---|---|---|
| unreachable | one wake (1.0 s) + 1.0 s = 2.0 s | `MAX_POLL_GAP_S` = 1.5 s + 1.0 s = 2.5 s |
| reseeder dead | stale after 0.6 s + one wake = 1.6 s | 0.6 s + 1.5 s = 2.1 s |
| secret changed | next mutation, I + R, + one wake = 3.5 s | I + 1.5 s = 3.5 s |

(The plan's 2.0 s shared-poll outage bound left out the `choice()` timeout.)

Simulated rows: the fleet split uses the in-process sidecar fleet from
`test_dead_v2_resilience.py` (two replicas, each with its own DEAD secret, one
lease table, 200 steps, 10 runs). The snapshot clone reuses E7's membership
scenario (`s2_fleet_sim`, deployed scheduler, n = 64, 10 seeds), scaled to
I = 30 s, with a bound of two renewals at TTL/3 = 30 s plus one poll gap
(62.5 s).

## Results (seconds)

| Fault | Per-host: mean (95% CI) | median | max | bound | Shared poll: mean (95% CI) | max | bound |
|---|---|---|---|---|---|---|---|
| DEAD unreachable, refused | 0.34 (0.27, 0.41) | 0.32 | 0.87 | 2.0 | 0.58 (0.47, 0.68) | 1.24 | 2.5 |
| DEAD unreachable, blackhole | 1.01 (0.93, 1.09) | 0.99 | 1.80 | 2.0 | 1.40 (1.27, 1.53) | 2.33 | 2.5 |
| Reseeder dies | 0.96 (0.90, 1.03) | 0.94 | 1.38 | 1.6 | 1.22 (1.11, 1.32) | 2.05 | 2.1 |
| Epoch secret changes | 0.95 (0.79, 1.12) | 0.88 | 2.42 | 3.5 | 1.01 (0.82, 1.20) | 2.63 | 3.5 |
| Snapshot clone (sim, I = 30 s, 10 runs) | 55.4 (52.9, 57.8) | 54.0 | 61.5 | 62.5 | not rerun | | |
| Fleet split at join (sim, 10 runs) | refused at acquire in every run; 0 address-steps served | | | 0 | | | |

All 400 live trials produced a signal and none exceeded its bound. In every
reseeder trial DEAD's own `/health` also reported `degraded`, and in every
secret-change trial the pool recorded the split and withdrew both hosts.

## Reading

- **A regression caught on the way.** The first per-host scheduler (IMP-11) woke
  on a fixed 1 s cap and called DEAD only at mutations, so a DEAD outage would
  have shown up to I + R later (37.5 s at the defaults). The wake delay is now
  drawn from DEAD, which restores a DEAD call per wake.
  `test_per_host_scheduler_still_reports_a_lost_dead_within_a_wake` fails on the
  earlier code.
- Per-host mode signals faster than the shared poll, because it wakes more
  often (at most every 1.0 s, against 1.5 s).
- The reseeder row is close to its bound (1.38 s against 1.6 s),
  because the bound has no slack for the HTTP round trip after DEAD turns stale.
- The snapshot clone is the only fault measured in tens of seconds, and the closest to its
  bound (61.5 s against 62.5 s): detection waits for the original's renewal after the twin's,
  one renewal period on. The restore triggers (IMP-9) cover the window before it.
- The fleet split needs no latency: the joining replica is refused a lane and
  never serves.

DIS-6(f) said alert latency was uncharacterised. At the controller's own
`/health` it is now bounded and measured as above. What an operator's
monitoring adds on top (scrape interval, alert rules) is outside the artefact.
