"""
Smoke tests of the vendored DEAD v2.0 package. The logic is tested in the
logical reimplementation; these check that the vendored copy imports and
runs as a package under shared.v2.
"""

import random
from types import SimpleNamespace

import pytest

from shared.v2.dead.epoch import HMACKeySchedule
from shared.v2.dead.leases import LaneLeaseTable
from shared.v2.membership import LaneLease, LocalLeaseTransport
from shared.v2.vip_allocator import EntropyProvider, HostRecord, VIPPool
from shared.v2.wiring import build_vip_pool

SECRET = bytes(range(32))
SCOPE = "concrete-v2"


class KeyProvider(EntropyProvider):
    """Epoch keys from a local schedule, local draws from a seeded PRNG; no HTTP."""

    def __init__(self, seed):
        self.schedule = HMACKeySchedule(SECRET)
        self.rng = random.Random(seed)

    def get_epoch_keys(self, scope, start, end):
        return [self.schedule.key(scope, e) for e in range(start, end + 1)]

    def get_epoch_key(self, scope):
        return self.schedule.key(scope, 0)

    def choice(self, seq, **kwargs):
        return self.rng.choice(seq)


def vip_cfg(**kw):
    base = dict(pool_cidr="10.0.2.0/24", reuse_timeout_s=2, mutation_interval=1,
                coordination_scope=SCOPE, replica_id=None, coordination_mode="lanes",
                lane_assignment="static", fleet_size=3, epoch_length_s=1.0,
                swaps_per_epoch=None, drift_window_epochs=120, max_clock_skew_s=0.0,
                quarantine_s=None, mutation_jitter_s=0.0, expected_secret_id=None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_static_lanes_never_share_an_address():
    k, m = 3, 4
    pools = [build_vip_pool(vip_cfg(replica_id=str(r)), KeyProvider(r)) for r in range(k)]
    hosts = [[HostRecord(f"r{r}h{j}", f"host-{r}-{j}", f"10.0.0.{10 * r + j + 1}", "s1", 1)
              for j in range(m)] for r in range(k)]
    t = 1_000_000.0
    for r in range(k):
        for h in hosts[r]:
            pools[r].choose_new_vip(h, t)
    for step in range(200):
        t += 0.25
        for r in range(k):
            h = hosts[r][step % m]
            pools[r].choose_new_vip(h, t)
        held = [h.current_vip for r in range(k) for h in hosts[r] if h.current_vip]
        assert len(held) == len(set(held)), f"collision at step {step}"


def test_leased_replicas_get_distinct_lanes():
    table = LaneLeaseTable(ttl_s=90, stale_s=10)
    clock = [1_000_000.0]
    leases = []
    for r in range(2):
        pool = build_vip_pool(vip_cfg(lane_assignment="lease"), KeyProvider(r))
        lease = LaneLease(LocalLeaseTransport(table, lambda: clock[0]), pool)
        lease.tick(clock[0], [])
        leases.append(lease)
    assert {l.lane for l in leases} == {0, 1}


def test_legacy_pool_is_uncoordinated():
    pool = build_vip_pool(vip_cfg(coordination_scope=None, fleet_size=None), KeyProvider(0))
    assert type(pool) is VIPPool and pool.lanes is None


def test_dead_v2_app_serves_the_v2_endpoints(monkeypatch):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from shared.v2.dead import server
    from shared.v2.dead.server import app

    client = TestClient(app)
    assert client.get("/health").status_code in (200, 503)
    keys = client.get("/epoch_keys", params=dict(scope=SCOPE, start=0, end=3)).json()
    assert len(keys["keys"]) == 4
    # Without DEAD_LEASE_FRESH a start is taken as a restart: no new leases for one TTL.
    refused = client.post("/lane_lease", params=dict(scope=SCOPE, lanes=2))
    assert refused.status_code == 409 and refused.json()["reason"] == "restarting"
    monkeypatch.setattr(server, "lease_table", LaneLeaseTable(ttl_s=90, stale_s=10))
    grant = client.post("/lane_lease", params=dict(scope=SCOPE, lanes=2)).json()
    assert grant["lane"] in (0, 1)
    assert "value" in client.get("/entropy_int", params=dict(bits=64)).json()
