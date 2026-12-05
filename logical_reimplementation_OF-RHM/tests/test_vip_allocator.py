import pytest
import time
from controller.vip_allocator import EntropyProvider, HostRecord, VIPPool

N_RESERVED = 5
EPOCH_KEY = "test-epoch-key-2026"


class _StubCoordinatedProvider(EntropyProvider):
    """Minimal stand-in for DEAD's epoch-key interface, with no HTTP transport."""
    def get_epoch_key(self, scope):
        return EPOCH_KEY

    def choice(self, seq, **kwargs):
        return seq[0]


def _reserve_first(pool, count=N_RESERVED):
    """Reserve the leading slots positionally, as the S2 harnesses do."""
    for slot in pool.available_vips[:count]:
        pool.in_use_map[slot] = "reserved"

@pytest.fixture
def small_pool():
    # A small pool with only a few IPs: 10.0.1.1 to 10.0.1.6 (approx)
    return VIPPool("10.0.1.0/29", reuse_timeout_s=10)

@pytest.fixture
def host_a():
    return HostRecord("h1", "host-a", "10.0.0.1", "s1", 30)

@pytest.fixture
def host_b():
    return HostRecord("h2", "host-b", "10.0.0.2", "s1", 30)

def test_initial_assignment(small_pool, host_a):
    vip = small_pool.assign_initial_vip(host_a)
    assert vip in small_pool.available_vips
    assert host_a.current_vip == vip
    assert small_pool.in_use_map[vip] == host_a.host_id

def test_no_collision(small_pool, host_a, host_b):
    vip_a = small_pool.assign_initial_vip(host_a)
    vip_b = small_pool.assign_initial_vip(host_b)
    assert vip_a != vip_b

def test_reuse_timeout(small_pool, host_a):
    # Force deterministic time
    start_time = 1000.0
    
    # 1. Assign first vIP
    vip1 = small_pool.choose_new_vip(host_a, now=start_time)
    
    # 2. Mutate immediately (release vip1)
    vip2 = small_pool.choose_new_vip(host_a, now=start_time + 1)
    assert vip1 != vip2
    
    # 3. Verify vip1 is blocked
    assert small_pool._is_recently_used(host_a.host_id, vip1, start_time + 5) == True
    
    # 4. Assign a new vIP (should succeed and not be vip1)
    vip3 = small_pool.choose_new_vip(host_a, now=start_time + 5)
    assert vip3 != vip1
    assert vip3 != vip2
    
    # 5. Advance time past timeout (1001 + 10 = 1011). At 1012 vip1 should be free.
    assert small_pool._is_recently_used(host_a.host_id, vip1, start_time + 12) == False

def test_exhaustion(small_pool, host_a):
    # Pool 10.0.1.0/29 has 6 usable IPs (.1 to .6)
    # Occupy all
    hosts = [HostRecord(f"h{i}", f"host-{i}", f"10.0.0.{i}", "s1", 30) for i in range(6)]
    for h in hosts:
        small_pool.assign_initial_vip(h)
        
    # Try to add one more
    extra = HostRecord("extra", "extra", "10.0.0.99", "s1", 30)
    with pytest.raises(RuntimeError):
        small_pool.assign_initial_vip(extra)

def test_from_candidates_matches_cidr_pool():
    """
    A pool built from an explicit 14-element candidate list must behave
    identically to a /28, which is what lets the port axis reuse the IP axis's
    coordination code rather than reimplementing it.
    """
    ip_pool = VIPPool("10.0.1.0/28")
    port_pool = VIPPool.from_candidates([str(p) for p in range(49152, 49166)])

    # /28 yields 14 usable hosts; the port window is sized to match.
    assert len(ip_pool.available_vips) == len(port_pool.available_vips) == 14

    # The candidate pool is not CIDR-backed, so .network must not be relied on.
    assert port_pool.network is None
    assert ip_pool.network is not None

    _reserve_first(ip_pool)
    _reserve_first(port_pool)

    ip_free = [v for v in ip_pool.available_vips if v not in ip_pool.in_use_map]
    port_free = [v for v in port_pool.available_vips if v not in port_pool.in_use_map]
    assert len(ip_free) == len(port_free) == 9

def test_from_candidates_rejects_empty_and_duplicate_lists():
    with pytest.raises(ValueError):
        VIPPool.from_candidates([])
    with pytest.raises(ValueError):
        VIPPool.from_candidates(["49152", "49153", "49152"])

def test_from_candidates_coordination_slot_parity():
    """
    Under a shared epoch key, both construction paths must resolve a given
    replica_id to the same *position* in the sorted-then-shuffled candidate list.
    random.Random(key).shuffle() is determined by key and list length, so equal
    positions are the equivalence that makes the two axes comparable.
    """
    for replica_id in ("0", "1", "2", "3", "4"):
        ip_pool = VIPPool(
            "10.0.1.0/28",
            entropy_provider=_StubCoordinatedProvider(),
            replica_id=replica_id,
            coordination_scope="test-scope",
        )
        port_pool = VIPPool.from_candidates(
            [str(p) for p in range(49152, 49166)],
            entropy_provider=_StubCoordinatedProvider(),
            replica_id=replica_id,
            coordination_scope="test-scope",
        )
        _reserve_first(ip_pool)
        _reserve_first(port_pool)

        ip_choice = ip_pool.choose_new_vip(
            HostRecord("h1", "host-1", "10.0.0.1", "s1", 60), now=1000.0)
        port_choice = port_pool.choose_new_vip(
            HostRecord("h1", "host-1", "10.0.0.1", "s1", 60), now=1000.0)

        ip_free = sorted(v for v in ip_pool.available_vips if v != ip_choice
                         and v not in ip_pool.in_use_map)
        port_free = sorted(v for v in port_pool.available_vips if v != port_choice
                           and v not in port_pool.in_use_map)

        # Reconstruct the pre-selection sorted candidate lists and compare positions.
        ip_candidates = sorted(ip_free + [ip_choice])
        port_candidates = sorted(port_free + [port_choice])
        assert ip_candidates.index(ip_choice) == port_candidates.index(port_choice), \
            f"replica_id={replica_id} resolved to different slots across axes"

def test_from_candidates_coordination_is_collision_free():
    """Distinct replica_ids must select distinct ports under a shared epoch key."""
    candidates = [str(p) for p in range(49152, 49166)]
    chosen = []
    for i in range(5):
        pool = VIPPool.from_candidates(
            candidates,
            entropy_provider=_StubCoordinatedProvider(),
            replica_id=str(i),
            coordination_scope="test-scope",
        )
        _reserve_first(pool)
        chosen.append(pool.choose_new_vip(
            HostRecord("h1", "host-1", "10.0.0.1", "s1", 60), now=1000.0))

    assert len(set(chosen)) == len(chosen), f"replicas collided: {chosen}"
