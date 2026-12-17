# Strong Entropy, Weak Guarantees

Research artefact for two papers on entropy governance in distributed moving target defence:

- Strong Entropy, Weak Guarantees: Governance Failures in Distributed Moving Target Defence. ESORICS 2026. The code as accepted is tagged `esorics2026`.
- Entropy Governance in Distributed Moving Target Defence: Failure Modes and Coordination Without Communication, the journal extension. DEAD v2.0 and experiments E1 to E22.

Every result in both papers comes from the unauthenticated plaintext research prototype in this repo. The packaged service is a separate project, `dead-entropy-service`.

## Layout

- `logical_reimplementation_OF-RHM/` in-process OF-RHM model, DEAD v1.0, v1.1 and v2.0 (`controller/lanes.py`, `membership.py`, `health.py`, `wiring.py`, `controller/dead/epoch.py`, `leases.py`), and the logical experiments E1 to E11 and E20 to E22. Results in `documentation/results/`.
- `concrete_reimplementation_OF-RHM/` Mininet/OVS/os-ken testbed with five controller replicas, and the testbed experiments E12 to E19. `shared/v2/` is the v2.0 code vendored from the logical tree by `tools/sync_v2.py`. Results in `results/v2_cost/`, write-up in `documentation/V2_COST_RESULTS.md`.
- `dead/`, `eval/`, `nist/` standalone conference reproductions (ESORICS Table 2, the Table 3 S4c row and the EMN statistical tests).

Which script gives which experiment is in [`ARTIFACT.md`](ARTIFACT.md).

## Setup

Python 3.13 or later.

```bash
pip install -r logical_reimplementation_OF-RHM/requirements.txt
```

The top-level `requirements.txt` pins the versions the conference modules ran with. The testbed needs Linux with Mininet, Open vSwitch and sudo, plus `os-ken`, `psutil` and `httpx` (`make install` in `concrete_reimplementation_OF-RHM/`).

## Tests

```bash
cd logical_reimplementation_OF-RHM && python3 -m pytest tests --ignore=tests/e2e
cd concrete_reimplementation_OF-RHM && make test-v2
```

`test_v2_stack.py::test_two_static_lane_replicas_never_collide` runs two live stacks on wall-clock time and can fail on a loaded machine.

## December 2026 reruns

Withdrawal now allows for clock skew: `safe_until` comes forward by twice `max_clock_skew_s`. E14, E16, E18 and E19 were rerun on this code in December 2026, and E14 now also samples replica state every 0.5 s. E7 in the logical model was rerun with the same change. Where `results/v2_cost/` holds more than one summary for an experiment, the journal version uses the latest, and `documentation/V2_COST_RESULTS.md` names the file behind each table. E12, E13, E15 and E17 come from the October campaign.

## Raw testbed data

`results/v2_cost/raw/` only holds the campaign checkpoints. The full per-run logs for E12 to E19 (about 1.2 GB) are too big for git and are available from the corresponding author on request. `experiments/v2_checks.py` and `experiments/e18_investigate.py` need them unpacked into `results/v2_cost/raw/`.

## Notes

Linux is recommended for full `/dev/urandom` kernel entropy pool behaviour. The prototype's DEAD daemon has no authentication or TLS, so keep it on loopback.
