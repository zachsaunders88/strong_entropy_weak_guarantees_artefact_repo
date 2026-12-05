# Cost campaign: the smaller checks (2026-11-04)

Checks of the cost campaign, against the tracked checkpoints and the E14, E17 and E19 raw folders. Numbers measured from the runs come from `experiments/v2_checks.py`, which writes `results/v2_cost/checks/step3.json`; the rest (E12 figures, the report's E14 means, E17 DNS CPU, the logical E6 row) are read off `V2_COST_RESULTS.md` and `logical_reimplementation_OF-RHM/documentation/results/S2_local_state_divergence_results.md`. Summary: nothing changes a cost result, but one check turned up an S2 result that the E14 table hides (item 3).

## 1. Meter overhead

The 10.7% in the report is the ratio of the means over 5 on/off pairs (B1, I = 2 s). Paired by round it is +7.0, +9.3, +8.3, +4.7 and +26.6%. The last pair has an unusually low meter-off run (3.56 ms against 4.13 to 4.28 ms for the others), so the median of 8.3% is the better figure. For the methods: the meter adds about 8% controller CPU per mutation (10.7% pooled), and every cost cell ran with it on, so comparisons between configurations stand and absolute controller CPU is a little high. The overhead was measured on B1 only. B3 and B4 make more metered DEAD calls, so their overhead may be somewhat larger in absolute terms.

## 2. Host drift

Confirmed, and it does not affect the comparisons.

- E13, I = 2 s: B1 rises from 3.60 to 4.33 ms per mutation over the ten rounds, steadily through the second sitting (rounds 2 to 9). Within a round the ratio to B1 holds: B2 1.23x (1.07 to 1.33), B3 1.89x (1.65 to 2.08), B4 1.93x (1.63 to 2.12). At I = 30 s, B1 goes from 9.7 to 12.8 ms and the ratios are 1.28, 1.96 and 2.06.
- E14: round 0 is the outlier. Controller overhead against B1 in round 0 is B2 +53, B3 +59, B4 +35 core-s/h. In rounds 1 to 4 it is B2 +20.6 (20.0 to 21.4), B3 +39.6 (36.8 to 44.4), B4 +41.9 (38.2 to 46.3). The report's means (+27.1, +43.4, +40.6) include round 0 and overstate B2. DEAD CPU over B1 in rounds 1 to 4: B2 +16, B3 +30, B4 +32.

For the paper: quote within-round differences or ratios against B1 from rounds 1 to 4 (or medians over all five), and give the round-to-round spread as machine variation. B4 costs about the same as B3 on every measure.

## 3. B0 probe success: S2, not flow expiry

The E14 `probe ok` column counts an answer from any backend as success. Splitting failed probes from probes answered by the wrong backend (E14, 5 runs of 9,600 probes per configuration):

| Config | failed | misdelivered | answered by the right backend |
|---|---|---|---|
| B0 | 0.82% | 5.85% (0 to 9.7) | 93.3% |
| B1 | 0.34% | 6.11% (5.1 to 7.1) | 93.5% |
| B2 | 0.27% | 5.29% (4.8 to 5.9) | 94.4% |
| B3 | 0.10% | 0 | 99.9% |
| B4 | 0.06% | 0 | 99.9% |

E17's probes agree on misdelivery (B0 4.0%, B1 6.2%, B2 6.1%, B3 and B4 0), but not on failures: E17's B0 failure rate is 0.05%, so the failure part below rests on E14 alone.

B0's extra failures are cross-replica collisions on static addresses. In B0 each replica draws its 8 hosts' addresses once from the /24 without coordination, and 0, 3, 3, 4 and 2 addresses were shared between two replicas' hosts in the five runs (birthday expectation 640/254 = 2.5). Those addresses carry 51 to 84% of B0's failed probes in the runs that had any, and about half the probes to them reach the other backend. Round 0 had no shared address and 100% success. So it is not flow-entry expiry or DNS TTL, and nothing says mutation improves reachability.

This is S2 on the network at the deployed scale (k = 5, m = 8, n = 254, I = 30 s), which E19 (m = 1, n = 9 and 25) doesn't cover: uncoordinated and v1.1 replicas send 5 to 6% of requests to the wrong backend, v2.0 none. For B0 the cause is shown directly (the shared addresses above). For B1 and B2 it is inferred, since E14 sampled no replica state: B3 and B4 mutate the same way with no misdelivery, and E19 puts misdelivery outside a collision at 0.2 to 0.7%. The paper should give that support rather than call it measured. Worth a sentence in EV-15 or next to E19. `cost_e14_steady_state.py` now records `probe_misdelivered` for any future run, and the report notes that this run's `probe ok` includes misdelivery.

## 4. DNS server CPU

63.5 to 68.6 core-s/h in every configuration, B0 included, at about 2.2 to 2.4 ms CPU per resolution. Resolutions equal probes (`resolve always`, 40 hosts at 0.2 requests/s, 9,600 per run), so the DNS load is set by the prober and is the same with or without mutation. Shared background, not governance cost. For resolver load, quote E17's DNS CPU per 1,000 resolutions (1.8 to 2.0 s) rather than E14's core-seconds.

## 5. E19 B3 at n = 9: 0.0% against 2.12%

At n = 9 the pool is below the capacity bound n >= k(m + T) = 15, and lanes hold one or two addresses. The two models handle a host left on an address its lane has given up differently:

- The logical E6 harness (`tests/s2_local_state_divergence.py`, strategy `dead_v2`) has its own event loop and no lane-safety withdrawal. The host keeps the address, and when another lane takes it that is a collision: 2.12%, beside 2.50% failed mutations.
- The testbed runs the deployed `MutationScheduler`, whose `enforce_lane_safety` withdraws the host one poll before another replica could take the address. 168 withdrawals over the ten runs, 2.47% of host-time unserved, 0 collisions.

So the 0% is the fail-closed design working: where E6 records a collision, the testbed withdraws the host. That much is safe to say. The two figures are not otherwise comparable, because n = 9 puts the testbed in a much harsher regime than E6:

- The deployed quarantine is I + R + `MAX_POLL_GAP_S` + 2 x skew = 2 + 0.5 + 2.5 + 1.0 = 6 s, which is 3 I at I = 2 s (`wiring.default_quarantine_s`). E6 uses (1 + f) I = 1.5 I with no skew. The fixed terms don't scale with I, so the short interval E19 uses makes lanes far more often empty on the testbed.
- 59% of B3's mutation attempts fail on the testbed against 2.50% failed mutations in E6, and the units differ: a failed host stays due and retries at every wake, so the testbed counts attempts. Only about 4,000 mutations succeed in the measurement windows against about 8,900 scheduled (10 runs x 400 s x 5 hosts at a mean gap of 2.25 s), so hosts move at under half the configured rate.

The testbed's 2.47% unserved and E6's 2.12% collisions are close by coincidence, not one for one. In the paper, give the 0% with the withdrawal explanation and, if n = 9 is reported at all, note the reduced mutation rate as its cost. At n = 25 both give 0 (1.2% failed attempts on the testbed, no withdrawals). The logical fleet simulator behind E7 (`tests/s2_fleet_sim.py`) runs the deployed scheduler and does withdraw; only the E6 harness lacks it.

## 6. E12 oddities

- **One hop faster than local at c = 100** (entropy_int 1,074 against 915 req/s). The local run pinned DEAD to core 2 and the client to 4 to 7; the link run did not pin. DEAD's CPU use at c = 100 is 0.70 cores pinned against 0.89 unpinned, so the pinned core is likely also doing the loopback network work, which is charged to softirq rather than to DEAD. Most likely a pinning effect rather than a network one, though there was no unpinned local run to confirm it. Quote the local, pinned figures for per-request cost and the link figures for what a replica sees.
- **lease_release at half the throughput.** A harness artefact. Each measured release first acquires a fresh lease (`cost_dead_client.py`, a release needs a lease to release), so throughput and DEAD CPU per request count two requests. Latency is timed over the release alone and matches the other endpoints (p50 1.37 ms). Halving the CPU figure gives about 600 us per release, the same as lease_acquire. Say so if lease_release throughput appears anywhere.
