# E18 investigation (2026-11-03)

The three open E18 questions, checked against the raw run folders (`results/v2_cost/raw/e18_20261101T043411Z/`). Every number here comes from `experiments/e18_investigate.py`. Summary: item 1 and item 3 are metric artefacts, and item 2 is two real coordination bugs in the v2 code.

## 1. one_drop probe failures: metric artefact

`one_run` filters probes to the affected replica's hosts but divides `unserved_frac` by all `k*m` hosts. On the same footing they agree:

| Cell | unserved, affected hosts | probe fail, affected hosts | probe fail, other hosts |
|---|---|---|---|
| B3 one_drop | 0.630 | 0.632 | 0.0039 |
| B4 one_drop | 0.643 | 0.642 | 0.0003 |
| B3 all_drop | 0.630 | 0.630 | n/a |

No prober, DNS or switch problem. Fix in the report: give unserved over affected hosts, or say which denominator each column uses.

## 2. one_drop duplicate vIPs: real, two bugs

### 2a. Withdrawal starved by blocking DEAD calls (one_drop, B3 and B4)

14 duplicate pairs in 11 of 20 one_drop runs, lasting 0.5 to 12 s each. Every pair has the same shape:

- One of replica 0's hosts holds an address it drew 1 to 10 s before the fault.
- A healthy replica draws the same address 19 to 44 s after the fault.
- The duplicate ends when replica 0 withdraws, at 29 to 47 s.

Cause: with DEAD dropped (iptables DROP, not a refused connection), each allocation attempt blocks about 2.0 s before failing. Failed hosts stay due, so one `poll_once` pass works through all 8 hosts serially, about 16 s per pass. `enforce_lane_safety` only runs at the end of a pass, and `MAX_POLL_GAP_S` (1.5 + 1.0 s, "a margin for DEAD round trips during a poll") assumes passes are short. `safe_until` is right; it just isn't checked in time. Example, B3_one_drop_3: r3 draws 10.0.1.231 at t = 28.0 while replica 0's h7 still holds it, and replica 0's next safety check is at 39.2.

The logical E7 didn't show it because the simulated DEAD outage fails instantly. E19's 0% is unaffected (no faults there). But a v2.0 claim of 0 collisions under a partial DEAD outage would be wrong until this is fixed.

### 2b. Lease authority restart forgets grants (B4 restart)

14 pairs in 8 of 10 B4 restart runs, all 26 to 28 s after the restart, all under 1 s. The restarted `LeaseTable` is empty, so `acquire` returns `usable_from = now`. Each replica learns its lease is gone only at its next renewal, at about 27 s with TTL 90 s and renew fraction 1/3. The first replica to re-acquire can get a lane whose old holder has not renewed yet. It then draws there before that holder withdraws, which happens within about half a second. The module docstring covers expiry and fork, not an authority restart.

## 3. Restart recovery of 235 s: metric artefact

`HealthWatch.recovered` resets on any sample that is not `healthy` with m placed. A `healthy` replica with m - 1 placed is just a mutation in flight: 44 such episodes before any fault, median 0.21 s, max 0.82 s. So the metric returns the time from `t_clear` to the last routine mutation before the run ends. For restart, `t_clear` is set straight after the restart, at the start of the 200 s hold, hence about 235 s. The other scenarios' 14 to 42 s have the same flaw in a 60 s window.

Recomputed, ignoring sub-second m - 1 dips while healthy (restart counted from DEAD back up, fault + 5 s):

| Scenario | B3 median (range) | B4 median (range) |
|---|---|---|
| one_drop | 1.4 s (0.9 to 2.0) | 1.1 s (0.3 to 1.8) |
| all_drop | 1.8 s (1.4 to 2.1) | 1.4 s (1.0 to 1.9) |
| degraded | 0.0 s (0.0 to 0.7) | 0.3 s (0.0 to 0.8) |
| restart | 1.9 s (1.5 to 154.6) | 22.1 s (1.5 to 23.8) |

The B3 restart outlier is one isolated `degraded` blip on replica 1 at 151 s in run 3. B4 restart's 22 s is the lease loss above: every replica withdraws at its first renewal after the restart (26 to 29 s) and re-leases.

## Also

- **Failed mutations, B4 against B3 (351 against 95 per run):** all on replica 0, during the hold. B4's attempts fail in 0 s (no lane after the lease lapses, so there is no DEAD call) and retry at every wake; B3's block for 2 s each. This is a count of retries, not a cost, and isn't comparable across configs. It's not the 04ca50d spin either (about 1.7 attempts/s).
- **B4 one_drop withdraws earlier** (29 s against 39 s), because the lease lapses before the lane-safety check comes round.

## Fixes

Both bugs are fixed in the v2 code, and the metrics in `experiments/cost_e18_failure.py`.
