# DEAD v2.0 on the concrete testbed: cost extension

Scope: NET-0 to NET-7, E12 to E19, configurations B0 to B4.
State (2026-10-19): code built and tested on the Mac; nothing that needs Mininet has run yet. The Kali steps are below. Generated results go to `documentation/V2_COST_RESULTS.md` (`make v2-report`).

## What was built

| Path | What |
|---|---|
| `shared/v2/` | DEAD v2.0 vendored from the logical tree by `tools/sync_v2.py` (imports rewritten, nothing else). `shared/v2/SOURCE` holds the hashes; `tests/test_v2_sync.py` fails if the copy drifts. Do not edit it; edit the logical code and re-sync. |
| `shared/v2_stack.py` | One controller replica's v2.0 stack, configured from `OFRHM_*` environment variables: pool (with `OFRHM_POOL_SIZE` and withdrawal hook), per-host scheduler with mutation spans, lease, health, DEAD provider that meters every call, `/health` `/state` `POST /restore` `POST /leave` server. |
| `shared/costmeter.py` | JSONL cost records: `mutation` (stage times, DEAD calls), `barrier` (switch commit), `counters` (DEAD calls by endpoint and purpose, OpenFlow messages), `withdraw`, `ready`. Off unless `OFRHM_COSTMETER` is set. |
| `controller/ofrhm_v2_app.py` | os-ken app on the v2.0 stack, safe with several replicas on one switch (see below). `controller/ofrhm_app.py` is unchanged and still reproduces the published v1.1 network results. |
| `dead/` | Shim: `uvicorn dead.server:app` now serves DEAD v2.0. The v1.1 daemon behind the published results is `dead_v11/` (`make run-dead-v11`). v2.0 keeps every v1.1 field and endpoint the old experiments read. |
| `controller/dns_server.py` | Unchanged by default; `OFRHM_STATE_GLOB` merges per-replica state files, `OFRHM_DNS_COUNT_FILE` counts resolutions. |
| `topology/ofrhm_multi_topo.py` | `Testbed`: k replicas, each in its own Mininet host on a management network, DEAD on its own host, shared core switch, one internal switch per replica. Interactive: `make run-v2-topo`. |
| `topology/backend_server.py` | Backends answer HTTP with their host id (misdelivery detection) and echo TCP on 9000 (long-lived flows). |
| `tools/resource_sampler.py` | CPU core-seconds and RSS per role at 1 Hz (psutil). |
| `tools/osken_manager.py` | Minimal `ryu-manager` for os-ken 4.x, used only if no `ryu-manager` is on the path. |
| `experiments/cost_*.py`, `experiments/s2_network_coordinated.py` | E12 to E19 (table below) and their shared runner (`cost_testbed.py`), prober and clients. |
| `experiments/cost_report.py` | Markdown tables and figures from the newest result JSON of each experiment. |
| `tests/test_v2_*.py` | 28 tests: sync, vendored package, stack (two live replicas against a real DEAD), app against a fake datapath, analysis helpers. |

Logical tree: `controller/wiring.py` now holds `build_vip_pool` and the timing defaults (moved out of `controller/app.py`, which re-exports them) so they can be vendored. Logical suite 96/96 after the move.

### How several replicas share a switch

With OVS multi-controller (EQUAL role) every replica receives every packet-in, so forwarding by packet-in would send k copies of each flood. The v2 app instead installs, on every switch, priority 0 `NORMAL` (OVS L2) and priority 5 "ARP for a pool address or IPv4 to a pool address goes to the controller", identically from every replica (cookie 0). A replica answers ARP and installs the Case 1 rewrite (`dst=vIP -> rIP`, `src=rIP -> vIP` back to the client, output `NORMAL`) only for vIPs it holds, with its own cookie, and a mutation deletes only rules carrying that cookie. Two replicas holding one vIP (S2) both install the same match at the same priority; the later one wins, so clients reach the wrong backend, which E19 counts. Backend MACs are derived from their rIPs (`host_mac`), so the controller needs no MAC learning.

The first packet of a Case 1 flow is released only after a barrier and a further `OFRHM_INSTALL_SETTLE_MS` (default 10). OVS updates its kernel megaflows a few milliseconds after a rule change, and a barrier does not wait for that. Without the delay, the backend's SYN-ACK went through a stale megaflow without the `rIP -> vIP` rewrite, the client reset it, and every first request to a new vIP took a 1 s SYN retransmission. This was found in the smoke pass on Kali: 13 of 13 first requests were slow before the change, 0 of 13 after, and 0 of 13 with megaflows disabled as a control. E17 reports `first slow/failed` so any return of the race is visible. Note also that `controller/dns_server.py` answers with a TTL equal to the mutation interval (the logical controller uses 5 s), so a client that caches answers for the TTL fails on about half its requests (E17 `fail (TTL cache)`).

## Running on the Kali machine

Everything is on `journal_submission_version`. Commands run from `concrete_reimplementation_OF-RHM/` as the `kali` user unless they say `sudo`; the Makefile targets add `sudo -E` where Mininet needs it.

### 1. Get the code and check the machine

- `git fetch && git checkout journal_submission_version && git pull`.
- The published runs used this machine's source-built Mininet, OVS and the `~/.local/bin/ryu-manager` wrapper (see `SYSTEM_DOCUMENTATION_AND_RESULTS.md`); nothing there changes. `make verify-env` checks OVS and Mininet still work (`ovs-vsctl show`, `mn --test pingall`).
- New system packages: `sudo apt install linux-cpupower tmux iptables iproute2`. E18 needs netem: `sudo modprobe sch_netem` (no output means it loaded).
- `make install` (adds psutil, httpx, pytest), then `make test-v2` (sync check, 28 tests; the os-ken test needs `os-ken` importable as the user). The drivers run as root but import the user's site-packages (`cost_common._add_invoking_user_site`), so nothing needs installing for root. Check `sudo -E python3 -c "import psutil, httpx, os_ken"` anyway.
- If importing os-ken fails with `GreenSocket has no attribute 'sendmsg'`, eventlet's greendns is loading a system dnspython that imports trio (Kali does this). `tools/osken_manager.py` and `tests/conftest.py` set `EVENTLET_NO_GREENDNS=yes`, so the testbed and `make test-v2` are unaffected. For a manual import check, prefix it: `EVENTLET_NO_GREENDNS=yes python3 -c "import os_ken"`.
- If anything fails here, stop and fix it; every later step assumes it.

### 2. NET-0: pin the machine

- `sudo cpupower frequency-set -g performance`, then `cpupower frequency-info | grep governor` to check. In a VM this may not be available; the result JSONs record the governor either way, so note it and carry on.
- `nproc`. Set `PIN_DEAD` (one core, default 2) and `PIN_CLIENT` (the load generators, default 4-7) to cores that do not overlap, leaving 0 and 1 for the OS and OVS. Pass them on the command line (`make run-e12 PIN_DEAD=2 PIN_CLIENT=4-7`) or edit the Makefile. E15's two-instance capacity run also pins a second DEAD to core 3 (`--pin-dead "2;3"` in `run-e15`); change it if 3 is taken.
- Close everything else that uses CPU (browser, IDE, updates) for the whole campaign.
- The resource sampler finds each role with `pgrep -f` (`ofrhm_v2_app.py`, `uvicorn dead.server`, `dns_server.py`, `ovs-vswitchd`) and counts each match with all its descendants. While a run is going, do not leave a shell, editor, `tail` or `grep` whose command line contains one of those strings (for example `make run-dead`, or `vim controller/ofrhm_v2_app.py`): it would be counted, and so would everything it started. Each process is counted once even when a match is its ancestor (fixed in the smoke pass, where the `sudo -> sudo -u -> python3` chain had counted every service three times).
- `make run-clo7-overhead` once, as the anchor against the camera-ready numbers. If it is far off the published figures, the machine has changed and the new results need that caveat.

### 3. Smoke pass

- `make clean-mininet`, then `make run-v2-smoke` (about 25 minutes, everything once with tiny settings into `results/v2_cost/smoke/`).
- The Mininet paths have never run (see "Not validated" below), so expect this to break somewhere. Each step is one command; fix and rerun from the failing line rather than the whole target.
- After any failure, clean up before the next attempt: `make clean-mininet` and `sudo pkill -f "ofp-listen-host|uvicorn dead.server|dns_server.py|backend_server.py|cost_prober|iperf3"`. Leftover replicas hold their OpenFlow ports and the next run's controllers fail to bind.
- Logs for a run are under its `results/v2_cost/smoke/raw/<experiment>_<timestamp>/`.
- Passing means every step wrote a summary JSON and `python3 experiments/cost_report.py --results results/v2_cost/smoke --out results/v2_cost/smoke/report.md` produces tables without `n/a` where a value is expected. Commit and push any fixes before the long runs so the Mac copy stays in step.

### 4. Long runs

Run them inside `tmux` so a dropped session or closed terminal does not kill them: `tmux new -s v2`, start the run, detach with `Ctrl-b d`, reattach with `tmux attach -t v2`. Stop the machine (host and VM) sleeping or locking while a sitting runs.

**In daily sittings (the machine off overnight).** `tools/run_campaign.sh --until 22:30` (or `--hours 14`, or `make run-v2-campaign UNTIL=22:30`) runs the steps of the table below in order and stops by the given time; run the same command the next day and it carries on. It asks for the sudo password once and keeps it fresh for the sitting, logs each step to `results/v2_cost/campaign/<step>_<time>.log`, cleans up Mininet after each step, and leaves `results/v2_cost/campaign/<step>.done` when a step finishes (finished steps are skipped from then on; delete the marker to rerun one). `--status` prints where the campaign stands; `--poweroff` shuts the VM down at the end of the sitting; `--dry-run` shows what would run. To stop early at the next run boundary: `touch results/v2_cost/STOP`.

How it resumes: E13 to E19 keep a checkpoint per experiment (`results/v2_cost/raw/<experiment>_<hash>.ckpt.json`, keyed by the command's arguments) with every finished run, and exit with status 75 before a run that would not finish by the deadline. Rerunning the same command reuses the raw directory and skips finished runs, so a sitting cut short (Ctrl-C, a crash, power loss) loses at most the run in progress. Runs go round by round (every configuration once, then the next round), so the break between sittings falls between rounds rather than between configurations, and each summary records which sitting ran each run (`checkpoint` in the JSON). E12 and the two E15 capacity steps take about 20 minutes each and do not checkpoint; the script starts them only with 30 minutes left. Do not save the VM state or sleep the host mid-sitting: the testbed's timers, leases and DNS TTLs run on wall-clock time and the run in progress would be wrong; end the sitting first.

Latency and CPU figures (E12, E13, E14, E17, E15 capacity) are sensitive to load on the Windows host; keep it lightly used while those run. E16, E18 and E19 count events and are less affected.

In this order (E13 writes the request mix `results/v2_cost/b4_mix.json` that E15 replays):

| Target | Experiment | Default size | Machine time (approx.) |
|---|---|---|---|
| `make run-e12` | E12 endpoint cost, localhost and one hop | 7 endpoints x 3 concurrency x 10 runs x 2,000 requests | 20 min |
| `make run-e13` | E13 per-mutation breakdown, B1 to B4, I = 2 and 30 s, k = 1, m = 8; meter on/off check | 10 runs x 300 s per cell | 9 h |
| `make run-e14` | E14 steady state, B0 to B4, k = 5, m = 8, I = 30 s | 5 runs x 20 min per config (plan said 10 x 1 h) | 9 h |
| `make run-e15` | E15 load-model sweep (k x m x I, B3, B4), then capacity on 1 and 2 DEAD instances | 3 runs x 180 s per sweep cell; 30 s capacity steps | 10.5 h |
| `make run-e16` | E16 cold start (B2 to B4) and churn (B4: join, leave, crash, restart) | 5 runs | 2 h |
| `make run-e17` | E17 client and DNS cost, B0 to B4 | 5 runs x 15 min | 7 h |
| `make run-e18` | E18 failure paths, B3 and B4, four scenarios, I = 10 s | 10 runs | 7.5 h |
| `make run-e19` | E19 network-layer coordinated S2, n = 9 and 25, B1 to B3 | 10 runs x 200 intervals at I = 2 s | 8 h |

About 53 hours unattended in all. Every script takes `--runs` and `--duration` (and most `--configs`) to trim; a half-size pass (`--runs 5` for E13, E18, E19; `--runs 2` for E15) is about 30 hours and keeps t-intervals. Raw data goes to `results/v2_cost/raw/<experiment>_<timestamp>/`, summaries to `results/v2_cost/<experiment>_<timestamp>.json`. Prefer `tools/run_campaign.sh` (above) to `run-v2-all`, which stops at the first failure and cannot resume.

**If a run dies.** The summary JSON is written only when an experiment finishes. Clean up (step 3), then rerun the same command (or the campaign script): E13 to E19 resume from their checkpoint. E12 and E15 capacity start again; their partial raw output can stay, nothing reads it. `make v2-report` takes the newest summary per experiment, so do not rerun a single config with `--configs` after a full run unless you mean it to replace the full one in the report (move the full JSON aside if so, or merge by hand). If E13 died, rerun it before E15: `run-e15` passes `--mix results/v2_cost/b4_mix.json` to the capacity runs and they fail without it.

**If the host slept mid-sitting.** The VM freezes and, on waking, VirtualBox moves its clock forward. The checkpointed experiments compare the wall clock with the monotonic clock over each run: a run that lost more than a minute is thrown away, its raw files go to `<raw dir>/invalid_vm_freeze/`, it is logged under `invalidated` in the checkpoint, and it runs again (or the sitting pauses, if the jump took it past the deadline). E12 and E15 capacity are not checkpointed: rerun them if the host slept during them.

### 5. Report and bring back

`make v2-report` writes `documentation/V2_COST_RESULTS.md` and the figures. Commit and push:

- `results/v2_cost/*.json` (summaries), `results/v2_cost/b4_mix.json`, the `.log` files, `documentation/V2_COST_RESULTS.md` and its figures.
- The raw directories if they are small enough to push (check `du -sh results/v2_cost/raw`); otherwise keep them on the Kali machine and copy them somewhere safe. The summaries are what the write-up uses.
- The smoke results only if something in them is needed to explain a fix.

Before the write-up, check these in the report, since the paper's text depends on them:

- **E12 per-draw EMN cost** against `os.urandom`. Replaces the "1,065x slower" figure in the EV-14 paragraph (the Mac pilot gave about 7x per draw; see the pilot notes below).
- **E13 request mix** (`b4_mix.json`): draws per mutation and wake draws per replica-second. The code read says 2.0 and 1.33; the Mac pilot measured 2.0 and 2.6.
- **E15 capacity**: the knee in hosts for one and two DEAD instances at I = 30 s, m = 8.
- **E19**: collision rates at n = 9 and 25 against the logical E5/E6 and E20 rows (74 / 62 / 2% at n = 9, 34 / 26 / 0% at n = 25 for uncoordinated, v1.1, v2.0), within the scheduler difference noted under "Deviations".
- **CLO-7 anchor** from step 2, and the machine block (CPU, governor, kernel, virtualisation, OVS and os-ken versions) in any one result JSON, for the methods paragraph.

Then EV-15 in `5 Evaluation.tex` moves from run to built.

## What has and has not been validated

Validated on the Mac (Python 3.14, os-ken 4.2.2):
- The vendored package, the stack and the app's OpenFlow logic (tests above).
- The v2 app under real os-ken with eventlet monkey-patching (`tools/osken_manager.py`, no switch): two static-lane replicas against a live DEAD stayed healthy, mutated on schedule, 1.37 DEAD calls per mutation inside the mutation; one leased-lane replica renewed its lease and stayed healthy. The eventlet risk in the plan (NET-3 step 3) did not show here; E13's barrier and stage times are the check on the real switch.
- E12 (local) and E15 parts 2 and 3 end to end, as pilots (`results/v2_cost/pilot_mac/`, not reportable: laptop, unpinned, generator sharing cores with DEAD).
- The prober, long-flow client, backend and merged DNS together on localhost.

Not validated, needs Kali (expect the smoke pass to find something here):
- Mininet bring-up of `Testbed`: per-switch controller lists, the root-namespace management link, the gateway's on-link route for the pool.
- OVS behaviour the design relies on: packet-in delivered to all EQUAL-role controllers, `NORMAL` after `set_field`, masked `arp_tpa` and `ipv4_dst` matches.
- Running services as the invoking user inside namespaces (`sudo -u`), `--ofp-listen-host` with the Kali `ryu-manager` wrapper, psutil under root.
- `iptables` and `netem` on the DEAD host (E18).

## Deviations from the plan

- **Separate app.** NET-3 planned to change `controller/ofrhm_app.py`. Its forwarding-by-packet-in design cannot share a switch between replicas, so the v2 stack lives in a new app and the old one stays as the v1.1 baseline for the published results.
- **Vendored tests.** NET-1 planned to copy the logical unit tests. They import the logical fleet simulator and Flask app, so the concrete tree instead checks that the vendored code is identical (drift test) and smoke-tests it; the logic stays covered by the logical suite.
- **`ResilientVIPPool`** stays on the old `shared/vip_allocator.py`; only the S5 v1.1 experiment uses it.
- **Scale cap.** m is swept to 30, not 32: backend rIPs are 10.0.0.1 to .253, so k m is at most 240.
- **E14 size.** 5 x 20 min per configuration by default instead of 10 x 1 h (50 h).
- **E18.** The plan's "DEAD restart with two instances" needs a provider that fails over between DEAD URLs, which v2.0 does not have. E18 restarts the single instance (key service resumes from the shared secret; the lease table is lost, so leased replicas re-lease). Scale-out of key service is measured in E15 part 3 instead.
- **E19 expectations** are approximate: the logical E5 draws each host's delay from U[0, I/2], the testbed runs the deployed scheduler (per-host R = I/4 for B1 and B3, the shared poll for B2).

## Pilot observations (Mac, not reportable; check on Kali)

- **EMN cost per draw.** 4.5 us per 32-byte draw against 0.67 us for `os.urandom(32)`: about 7x, not the "1,065x slower" in the EV-14 paragraph. That figure compares EMN's per-block path with one bulk 5 MB `os.urandom` call (`evaluation_battery_expanded_testing.md`). Per draw, which is what allocation uses, the overhead is microseconds.
- **Request mix.** Measured under the os-ken smoke (B4, I = 2 s, m = 4): 2.0 `/entropy_int` per mutation (the next deadline's J and the address pick), as read off the code, but 2.6 wake-cap draws per replica-second rather than 1.33, because per-host firing also wakes when a host falls due. E15 replays E13's measured mix for this reason.
- **Capacity.** One unpinned DEAD instance on the laptop saturated at about 4,800 requests per second, a knee of about 20,000 hosts at I = 30 s and m = 8 (about 590 mutations per second). Two instances reached about 6,600 requests per second with the generator on the same cores, so the scale-out figure needs the pinned Kali run.
