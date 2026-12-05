import pytest
import time
from controller.mutation import MutationScheduler
from controller.vip_allocator import HostRecord, VIPPool

def test_mutation_scheduler():
    pool = VIPPool("10.0.1.0/24")
    # Fast mutation for test
    host = HostRecord("h1", "host-1", "10.0.0.1", "s1", mutation_interval_s=2)
    pool.assign_initial_vip(host)
    initial_vip = host.current_vip
    
    scheduler = MutationScheduler(pool, [host])
    scheduler.start()
    
    try:
        # Wait for mutation (interval 2s, check loop 1s)
        time.sleep(3.5)
        
        new_vip = host.current_vip
        assert new_vip != initial_vip
        assert len(host.history) >= 2 # Initial + 1 mutation
        
    finally:
        scheduler.stop()


# ---------------------------------------------------------------------------
# Firing times (S3, E10): shared poll versus per-host
# ---------------------------------------------------------------------------

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))


def _clusters(fires, k):
    return len({round(f[k], 9) for f in fires})


def test_shared_poll_collapses_host_schedules():
    """Characterisation of the legacy scheduler: hosts fall into step for good."""
    from s3_scheduler_model import simulate
    _, fires = simulate(30, 300, seed=1, hosts=10)
    assert _clusters(fires, 1) >= 6
    assert _clusters(fires, 299) <= 4


def test_hosts_do_not_share_firing_instants():
    from s3_scheduler_model import simulate
    hosts, intervals, R = 20, 200, 3.0
    _, fires = simulate(30, intervals, seed=2, hosts=hosts, mutation_jitter_s=R)
    assert _clusters(fires, intervals - 1) == hosts
    times = sorted(t for f in fires for t in f[1:])
    close = sum(1 for a, b in zip(times, times[1:]) if b - a < 0.001)
    # Independent firing: about N^2 * 1 ms / span coincidences by chance.
    span = times[-1] - times[0]
    expected = len(times) ** 2 * 0.001 / span
    assert close <= expected + 5 * expected ** 0.5 + 3
    # Each gap is I + J with J in [0, R], measured from the firing instant.
    gaps = [b - a for f in fires for a, b in zip(f, f[1:])]
    assert 30 <= min(gaps) and max(gaps) <= 30 + R + 1.0


def test_quarantine_must_cover_jitter():
    from types import SimpleNamespace
    import pytest
    from controller.app import build_vip_pool, default_quarantine_s, max_mutation_gap_s
    from controller.dead.epoch import HMACKeySchedule
    from test_dead_v2_lanes import SECRET, _KeyProvider, _vip_cfg
    provider = _KeyProvider(HMACKeySchedule(SECRET), 0)
    cfg = _vip_cfg(replica_id="0", fleet_size=5, mutation_jitter_s=6.0)
    assert max_mutation_gap_s(cfg) == 30 + 6 + 2.5
    assert build_vip_pool(cfg, provider).quarantine_s == default_quarantine_s(cfg) == 39.5
    with pytest.raises(ValueError, match="longest mutation gap"):
        build_vip_pool(_vip_cfg(replica_id="0", fleet_size=5, mutation_jitter_s=6.0,
                                quarantine_s=33.5), provider)
