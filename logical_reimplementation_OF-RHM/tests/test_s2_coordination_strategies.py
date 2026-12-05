"""
Property tests for the S2 coordination strategies in s2_coordination_strategies.py.

The lane strategies claim zero cross-replica collisions whatever each replica's
local in_use_map and history_by_host contain. These tests check that claim
against adversarially chosen local state, and pin down the published
mechanism's dependence on identical candidate lists as a characterisation test.
"""

import os
import random
import sys

REPO_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.abspath(REPO_ROOT))
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from controller.vip_allocator import HostRecord
from s2_coordination_strategies import (
    DriftingLanePool, DriftingPartition, EpochClockProvider, EpochKeyService,
    PublishedPool, RotatingLanePool, lanes_from_key,
)

POOL = [f"10.0.2.{i}" for i in range(6, 255)]
SCOPE = "property-test"


def _fleet(cls, k, service, reuse_timeout_s=1_000, **options):
    return [
        cls.build(POOL, entropy_provider=EpochClockProvider(service, random.Random(r)),
                  reuse_timeout_s=reuse_timeout_s, replica_id=str(r),
                  coordination_scope=SCOPE, fleet_size=k, **options)
        for r in range(k)
    ]


def _host(r):
    return HostRecord(f"r{r}", f"host-{r}", f"10.0.0.{r + 1}", "s1", 1)


def test_lanes_partition_the_shared_pool():
    for trial in range(200):
        k = 2 + trial % 6
        lanes = lanes_from_key(POOL, k, f"key-{trial}")
        flat = [a for lane in lanes for a in lane]
        assert sorted(flat) == sorted(POOL)
        sizes = [len(lane) for lane in lanes]
        assert max(sizes) - min(sizes) <= 1


def test_drifting_partition_is_identical_across_independent_trackers():
    service = EpochKeyService(epoch_length=1.0, seed="drift")
    key_at = lambda e: service.key_for(SCOPE, e)
    a = DriftingPartition(POOL, 5, 8, key_at)
    b = DriftingPartition(POOL, 5, 8, key_at)
    a.advance_to(300)
    for e in (50, 150, 300):    # b catches up in irregular jumps
        b.advance_to(e)
    assert a.lanes == b.lanes
    assert a.transferred_epoch == b.transferred_epoch
    assert sorted(x for lane in a.lanes for x in lane) == sorted(POOL)
    assert sorted(len(lane) for lane in a.lanes) == sorted(
        len(lane) for lane in lanes_from_key(POOL, 5, key_at(0)))


def test_lane_picks_are_disjoint_under_adversarial_local_state():
    rng = random.Random(7)
    for cls in (RotatingLanePool, DriftingLanePool):
        for trial in range(100):
            k = rng.randint(2, 7)
            service = EpochKeyService(epoch_length=1.0, seed=f"adv-{trial}")
            service.now = float(rng.randint(5, 50))
            pools = _fleet(cls, k, service)
            picks = []
            for r, pool in enumerate(pools):
                host = _host(r)
                # Arbitrary local history: each replica excludes its own random
                # subset of the pool, leaving at least one address per lane.
                excluded = rng.sample(POOL, rng.randint(0, len(POOL) // 2))
                pool.history_by_host[host.host_id] = [(a, service.now) for a in excluded]
                try:
                    picks.append(pool.choose_new_vip(host, service.now))
                except RuntimeError:
                    pass
            assert len(picks) == len(set(picks)), (cls.__name__, trial, picks)


def test_published_mechanism_collides_when_candidate_lists_diverge():
    """
    Characterisation, not a desired property: with a shared epoch key, two
    replicas whose candidate lists differ by one locally excluded address can
    select the same address. Searches a small key space for a witness.
    """
    pool = [f"10.0.1.{i}" for i in range(6, 15)]
    for trial in range(200):
        service = EpochKeyService(epoch_length=None, seed=f"witness-{trial}")
        pools = [
            PublishedPool.build(pool, entropy_provider=EpochClockProvider(service, random.Random(r)),
                                reuse_timeout_s=2, replica_id=str(r), coordination_scope=SCOPE)
            for r in range(2)
        ]
        # Replica 1 alone recently held one address; replica 0 has no history.
        pools[1].history_by_host["r1"] = [(pool[trial % len(pool)], 0.0)]
        picks = [p.choose_new_vip(_host(r), 1.0) for r, p in enumerate(pools)]
        if picks[0] == picks[1]:
            return
    raise AssertionError("no collision witness found; the published mechanism "
                         "behaved as if candidate lists were shared")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"PASS {name}")
