# Experiment map

Experiment IDs as in the journal version's experiment index (Section 5).

## Logical model

Run from `logical_reimplementation_OF-RHM/`. Results land in `documentation/results/`, figures in `documentation/results/figures/`.

| ID | Command | Results |
|---|---|---|
| E1 to E6, E10b, E20 to E22 | `python3 tests/s2_local_state_divergence.py --group E1` (any of those IDs, or `all`; `--quick` for a smoke run) | `s2_local_state_divergence.json`, `S2_local_state_divergence_results.md` |
| E5 figure | `python3 tests/plot_s2_pool_size_sweep.py` | `figures/fig_s2_pool_size_sweep.*` |
| E20, E21 axis comparison | `python3 tests/compare_axes.py`, `python3 tests/s2_port_axis_replication.py`, `python3 tests/plot_s2_mutation_space.py` | `s2_axis_equivalence.json`, `S2_port_axis_and_scaling_results.md` |
| E22 figure | `python3 tests/plot_s2_scaling.py` | `figures/fig_s2_scaling.*` |
| E7 | `python3 tests/s2_membership_experiment.py` | `s2_membership.json` |
| E8 | `python3 tests/s5_signal_latency.py --trials 50 --clone-runs 10` | `s5_signal_latency.json`, `S5_signal_latency_results.md` |
| E9 | `python3 tests/s3_scheduler_model.py` | `s3_scheduler_model.json`, `S3_scheduler_model_results.md` |
| E10 | `python3 tests/s3_tick_leakage.py` (per-host firing: `--mutation-jitter 7`) | `s3_tick_leakage*.json`, `S3_tick_leakage_results.md` |
| E11 | `python3 tests/s1_seed_space_cost.py` | `s1_seed_space_cost.json`, `S1_seed_space_cost_results.md` |
| SP 800-90B on EMN | `python3 tests/run_sp800_90b.py --tool-dir <path to NIST SP800-90B_EntropyAssessment>` | `sp800_90b_emn.json`, `SP800_90B_EMN_results.md` |
| SP 800-22 | `python3 tests/run_nist_battery.py` | `batter_eval_out/summary*.csv` (the trial `.bin` files are not tracked), `evaluation_battery_expanded_testing.md` |
| Heatmap and v2.0 diagrams | `python3 tests/plot_attacker_heatmap.py`, `python3 tests/plot_dead_v2_diagrams.py` | `figures/` |

Earlier conference experiments (S1 to S5 reproductions, DEAD v1.0 and v1.1 checks) are the `reproduce_*.py` and `verify_*.py` scripts in `tests/`.

## Network testbed

Run from `concrete_reimplementation_OF-RHM/` on Linux with Mininet and OVS. Most targets need sudo. Configurations B0 to B4 are defined in Section 5.1 of the journal version.

| ID | Command | Results in `results/v2_cost/` |
|---|---|---|
| E12 DEAD endpoint latency | `make run-e12` | `e12_dead_endpoints_*.json` |
| E13 mutation cost breakdown | `make run-e13` | `e13_mutation_breakdown_*.json`, `b4_mix.json` |
| E14 steady state | `make run-e14` | `e14_steady_state_*.json` |
| E15 capacity and scaling | `make run-e15` | `e15_*.json` |
| E16 membership | `make run-e16` | `e16_membership_*.json` |
| E17 DNS and client cost | `make run-e17` | `e17_client_*.json` |
| E18 failure behaviour | `make run-e18` | `e18_failure_*.json` (one summary per campaign; the journal version uses the December rerun, and `documentation/E18_INVESTIGATION.md` covers what the first campaign found) |
| E19 network-layer S2 | `make run-e19` | `e19_s2_network_coordinated_*.json` |
| All of the above | `make run-v2-campaign UNTIL=22:30` (resumable sittings) or `make run-v2-all` | |
| Tables and figures | `make v2-report` | `figures/`, `documentation/V2_COST_RESULTS.md` |
| DEAD v1.1 overhead anchor | `python3 experiments/clo7_dead_overhead.py --part a` with `dead_v11.server` started by hand (see `clo7_anchor/README.md`) | `clo7_anchor/` |

`PIN_DEAD` and `PIN_CLIENT` set the CPU pinning for E12 and E15; adjust them to the machine.

Conference testbed targets (`make run-s1`, `run-s2`, `run-s3-all`, `run-s4c`, `run-s5`, `run-s4d`) are unchanged.
