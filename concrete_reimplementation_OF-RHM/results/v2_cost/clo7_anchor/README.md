# CLO-7 anchor (run guide step 2), 2026-10-28

CLO-7 Part A (`experiments/clo7_dead_overhead.py --part a`) against the v1.1 daemon (`dead_v11.server`), the one behind the published figures. The script's `--start-dead` would have started `dead.server`, which now serves v2.0, so DEAD was started by hand. Reference: `results/clo7_dead_overhead_20260517T051509Z.json` (camera-ready, p50 1.18 ms / p99 2.11 ms, 977 req/s at c = 1000). Machine: `machine.json` (VirtualBox guest, 8 vCPU on a Ryzen 7 5800X, no cpufreq in the guest).

| c | n | p50 published | p50 unpinned | p50 pinned | req/s published | unpinned | pinned |
|---|---|---|---|---|---|---|---|
| 1 | 10,000 | 1.18 ms | 1.60 ms | 1.71 ms | 751 | 546 | 490 |
| 10 | 10,000 | 7.70 ms | 18.29 ms | 15.83 ms | 1,150 | 488 | 535 |
| 100 | 10,000 | 70.31 ms | 245.70 ms | 151.19 ms | 1,081 | 316 | 496 |
| 1000 | 10,000 | 77.24 ms | 289.03 ms | 157.68 ms | 977 | 332 | 575 |

Pinned: DEAD `taskset -c 2`, client `taskset -c 4-7`. Full grids are in the two JSON files; the figures from the pinned run are `*_pinned.{pdf,png}` (the published figures in `results/figures/` were restored from git).

**Reading.** This machine is about 1.4× slower per request and serves about half the throughput of the camera-ready machine, even pinned. The unpinned run spent 122 s in the kernel against 54 s in user space, which points to the cost of syscalls and loopback networking under VirtualBox. E12–E19 absolute figures are therefore not comparable with the camera-ready CLO-7 numbers. Comparisons within the campaign (B0–B4, k, m, I) are unaffected. The methods paragraph needs this caveat, and E15's capacity knee is a property of this machine, not of DEAD alone.

## Rerun after the host fix (2026-10-28, VirtualBox on AMD-V, x2APIC on)

The first two runs above were taken with VirtualBox running under Hyper-V (NEM, turtle icon), where waking a thread on another vCPU cost 214 µs. With Hyper-V off on the host, x2APIC on and a High Performance power plan, that wake costs 2–8 µs (`~/vm_bench/BASELINE_NEM.md` has the before and after). Files: `clo7_v11_hm_unpinned_*.json`, `clo7_v11_hm_pinned_*.json`, `fig_clo7_*_hm_pinned.*`.

| c | n | p50 published | p50 NEM pinned | p50 HM pinned | req/s published | NEM pinned | HM pinned |
|---|---|---|---|---|---|---|---|
| 1 | 10,000 | 1.18 ms | 1.71 ms | 1.50 ms | 751 | 490 | 614 |
| 10 | 10,000 | 7.70 ms | 15.83 ms | 8.82 ms | 1,150 | 535 | 921 |
| 100 | 10,000 | 70.31 ms | 151.19 ms | 83.73 ms | 1,081 | 496 | 895 |
| 1000 | 10,000 | 77.24 ms | 157.68 ms | 98.21 ms | 977 | 575 | 828 |

**Reading.** Under concurrency the machine is now within about 5–30% of the camera-ready one on p50 and about 15% on throughput. A single client is still about 25% slower per request. E12–E19 should run on this configuration (frozen in `machine.json`). The methods paragraph needs a short caveat: different machine, CLO-7 anchor 1.50 ms against 1.18 ms at c = 1. The NEM runs are kept only to document the fix and must not be reported.
