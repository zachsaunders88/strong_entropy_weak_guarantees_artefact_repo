"""
Coordination strategies for the S2 local-state divergence investigation.

DEAD v1.1 closes S2 by having every replica shuffle its candidate list with a
shared epoch key and take the slot at its replica_id. The guarantee holds only
if every replica shuffles the *same* list. VIPPool.choose_new_vip builds that
list after filtering through two pieces of replica-local state, in_use_map and
history_by_host, so any divergence in local state silently voids the guarantee.
The published harnesses never exercise this: they wipe the host's in_use_map
entry every step and clear current_vip, so _release_vip never runs and
history_by_host stays empty.

This module holds the strategies compared in s2_local_state_divergence.py. All
of them are VIPPool subclasses (or VIPPool itself), so they run on the real
in_use_map / history_by_host bookkeeping rather than a reimplementation of it.

  uncoordinated   VIPPool without a coordination scope (CSPRNG draw).
  dead_v1_1       VIPPool with a coordination scope: the published mechanism,
                  unmodified.
  shared_slot     Discards local state: slot taken from a key-derived
                  permutation of the shared pool, ignoring in_use_map and
                  history_by_host. Collision-free, but reuse policy is lost.
  rotating_lane   Key-derived partition of the shared pool, recomputed every
                  epoch; local filters applied only inside the replica's lane.
  drifting_lane   Proposed. Partition derived once from the key stream and then
                  perturbed by a few key-derived swaps per epoch; an address
                  moved into a lane is quarantined for one maximum mutation gap,
                  so its previous owner has moved off it before the new owner
                  can select it. Local filters applied inside the lane.

Design principle behind the lane strategies: every input to the cross-replica
decision (who may take which address) is common knowledge -- shared pool,
fleet size, epoch key -- and replica-local state is consulted only after that
decision, within the replica's exclusive region. If a replica's local state can
exclude arbitrary addresses and replicas do not communicate, zero collisions
can only be guaranteed when the sets of addresses each replica could
possibly select are pairwise disjoint given the shared inputs, i.e. a partition.
The lane strategies are that partition; what differs between them is how it
evolves over time.
"""

import hashlib
import hmac
import random
import secrets
import time
from typing import Callable, Dict, List

from controller.vip_allocator import EntropyProvider, HostRecord, VIPPool


# ---------------------------------------------------------------------------
# Epoch-key service with an explicit clock
# ---------------------------------------------------------------------------

class EpochKeyService:
    """
    In-memory stand-in for DEAD's EpochManager with a simulated clock.

    Keys are indexed by epoch number floor(now / epoch_length) and derived by
    HMAC from a per-run master secret, so the key for an epoch does not depend
    on the order in which epochs are requested. Past keys stay retrievable; the
    drifting-lane strategy needs them to replay partition history. The deployed
    EpochManager serves only the current key, so that is an interface extension.

    epoch_length=None means a single key for the whole run (the configuration
    every published S2 harness used).
    """

    def __init__(self, epoch_length=None, seed=None):
        self.epoch_length = epoch_length
        self.now = 0.0
        if seed is None:
            self._master = secrets.token_bytes(32)
        else:
            self._master = hashlib.sha256(f"epoch-master|{seed}".encode()).digest()

    def epoch_at(self, t: float) -> int:
        if self.epoch_length is None:
            return 0
        return int(t // self.epoch_length)

    def epoch_start(self, epoch: int) -> float:
        if self.epoch_length is None:
            return 0.0
        return epoch * self.epoch_length

    def key_for(self, scope: str, epoch: int) -> str:
        msg = f"{scope}|{epoch}".encode()
        return hmac.new(self._master, msg, hashlib.sha256).hexdigest()[:32]


class EpochClockProvider(EntropyProvider):
    """
    Per-replica provider: epoch keys come from the shared service, local draws
    from a replica-private generator. VIPPool.choose_new_vip only needs
    get_epoch_key(scope) and choice(seq), so the published code path runs
    unchanged on top of it.
    """

    def __init__(self, service: EpochKeyService, rng: random.Random, clock_offset: float = 0.0):
        self.service = service
        self.rng = rng
        # Replica clock minus true time; models skew in reading epoch boundaries.
        self.clock_offset = clock_offset

    def get_epoch_key(self, scope: str) -> str:
        return self.service.key_for(scope, self.current_epoch())

    def get_epoch_key_at(self, scope: str, epoch: int) -> str:
        return self.service.key_for(scope, epoch)

    def get_epoch_keys(self, scope: str, start: int, end: int) -> List[str]:
        """Batch interface of DEAD v2.0's /epoch_keys."""
        return [self.service.key_for(scope, e) for e in range(start, end + 1)]

    def current_epoch(self) -> int:
        return self.service.epoch_at(self.service.now + self.clock_offset)

    def choice(self, seq, **kwargs):
        return self.rng.choice(seq)


# ---------------------------------------------------------------------------
# Shared-input partition helpers
# ---------------------------------------------------------------------------

def keyed_permutation(shared_pool: List[str], key: str) -> List[str]:
    """Same shuffle construction as VIPPool.choose_new_vip, applied to the shared pool."""
    perm = sorted(shared_pool)
    random.Random(key).shuffle(perm)
    return perm


def lanes_from_key(shared_pool: List[str], fleet_size: int, key: str) -> List[List[str]]:
    """
    Balanced partition of the shared pool into fleet_size lanes.

    Positions of the keyed permutation are dealt round-robin. A key-derived
    offset rotates which lanes receive the extra addresses when fleet_size does
    not divide the pool, so no replica is permanently assigned the short lane.
    """
    perm = keyed_permutation(shared_pool, key)
    offset = random.Random(f"{key}|lane-offset").randrange(fleet_size)
    lanes = [[] for _ in range(fleet_size)]
    for pos, addr in enumerate(perm):
        lanes[(pos + offset) % fleet_size].append(addr)
    return lanes


class DriftingPartition:
    """
    Partition of the shared pool that evolves by key-derived swaps.

    Epoch 0 is a balanced keyed partition. Each later epoch applies
    swaps_per_epoch transpositions, each exchanging one address between two
    lanes, chosen by a generator seeded from that epoch's key. Lane sizes are
    therefore constant. Every replica that knows the key sequence computes the
    identical partition, so the tracker is per-replica state derived only from
    shared inputs.

    transferred_epoch[a] records the most recent epoch in which address a
    changed lanes; the pool uses it to enforce quarantine.
    """

    def __init__(self, shared_pool: List[str], fleet_size: int,
                 swaps_per_epoch: int, key_at: Callable[[int], str]):
        self.fleet_size = fleet_size
        self.swaps_per_epoch = swaps_per_epoch
        self.key_at = key_at
        self.epoch = 0
        self.lanes = [set(lane) for lane in lanes_from_key(shared_pool, fleet_size, key_at(0))]
        self.transferred_epoch: Dict[str, int] = {}

    def advance_to(self, epoch: int):
        while self.epoch < epoch:
            self.epoch += 1
            rng = random.Random(f"{self.key_at(self.epoch)}|drift")
            for _ in range(self.swaps_per_epoch):
                a = rng.randrange(self.fleet_size)
                b = rng.randrange(self.fleet_size - 1)
                b += b >= a
                if not self.lanes[a] or not self.lanes[b]:
                    continue
                la, lb = sorted(self.lanes[a]), sorted(self.lanes[b])
                x, y = la[rng.randrange(len(la))], lb[rng.randrange(len(lb))]
                self.lanes[a].remove(x)
                self.lanes[b].remove(y)
                self.lanes[a].add(y)
                self.lanes[b].add(x)
                self.transferred_epoch[x] = self.epoch
                self.transferred_epoch[y] = self.epoch

    def lane(self, index: int) -> List[str]:
        return sorted(self.lanes[index])


# ---------------------------------------------------------------------------
# Strategy pools
# ---------------------------------------------------------------------------

class _InstrumentedPool(VIPPool):
    """
    Adds the counters the experiment reads and the shared configuration the
    lane strategies need (shared pool and fleet size). Construction always goes
    through from_candidates, so the shared pool is exactly available_vips.
    """

    @classmethod
    def build(cls, candidates, *, entropy_provider, reuse_timeout_s,
              replica_id=None, coordination_scope=None, fleet_size=None, **options):
        pool = cls.from_candidates(
            candidates,
            reuse_timeout_s=reuse_timeout_s,
            entropy_provider=entropy_provider,
            replica_id=replica_id,
            coordination_scope=coordination_scope,
        )
        pool.fleet_size = fleet_size
        pool.reuse_violations = 0
        pool.eligible_total = 0
        pool._configure(**options)
        return pool

    def _configure(self, **options):
        if options:
            raise TypeError(f"Unexpected options for {type(self).__name__}: {options}")

    def _release_vip(self, host: HostRecord, timestamp: float):
        # Tolerant release: shared_slot ignores in_use_map, so another of this
        # replica's hosts may already have overwritten the entry.
        vip = host.current_vip
        if vip:
            if self.in_use_map.get(vip) == host.host_id:
                del self.in_use_map[vip]
            self.history_by_host.setdefault(host.host_id, []).append((vip, timestamp))
            host.current_vip = None

    def _replica_index(self) -> int:
        return int(self.replica_id) % self.fleet_size

    def _pick_in_lane(self, host: HostRecord, lane: List[str], now: float,
                      blocked=frozenset()) -> str:
        """
        Local filtering inside the replica's lane. Hard constraints (blocked
        addresses, this replica's other hosts) are never relaxed; the reuse
        history is relaxed only when it would leave no candidate, trading a
        reuse-policy violation for collision safety.
        """
        hard = [a for a in lane if a not in self.in_use_map and a not in blocked]
        soft = [a for a in hard if not self._is_recently_used(host.host_id, a, now)]
        if soft:
            self.eligible_total += len(soft)
            vip = self.entropy_provider.choice(soft, context=host.host_id)
        elif hard:
            self.eligible_total += len(hard)
            self.reuse_violations += 1
            vip = self.entropy_provider.choice(hard, context=host.host_id)
        else:
            raise RuntimeError(f"No eligible address in lane for host {host.host_id}")
        return vip


class PublishedPool(_InstrumentedPool):
    """
    DEAD v1.1 as published (or uncoordinated, without a scope). Selection is
    VIPPool.choose_new_vip, unmodified; only the counters are added.
    """

    def choose_new_vip(self, host: HostRecord, now: float = None) -> str:
        return VIPPool.choose_new_vip(self, host, now)

    # The published code consults in_use_map, so the strict release is kept.
    _release_vip = VIPPool._release_vip


class SharedSlotPool(_InstrumentedPool):
    """
    Synchronise by discarding local state. Host j of replica r takes position j
    of lane r of the keyed partition, regardless of in_use_map or reuse
    history. Disjoint across replicas by construction; reuse violations are
    counted rather than prevented.
    """

    def _configure(self):
        self.host_slots: Dict[str, int] = {}

    def choose_new_vip(self, host: HostRecord, now: float = None) -> str:
        if now is None:
            now = time.time()
        slot = self.host_slots.setdefault(host.host_id, len(self.host_slots))
        key = self.entropy_provider.get_epoch_key(self.coordination_scope)
        lane = lanes_from_key(self.available_vips, self.fleet_size, key)[self._replica_index()]
        if slot >= len(lane):
            raise RuntimeError(f"Lane too short for host slot {slot}")
        vip = lane[slot]
        if host.current_vip:
            self._release_vip(host, now)
        if self._is_recently_used(host.host_id, vip, now):
            self.reuse_violations += 1
        self.eligible_total += 1
        self._allocate_vip(host, vip)
        return vip


class RotatingLanePool(_InstrumentedPool):
    """Keyed partition recomputed from each epoch's key; local filters inside the lane."""

    def choose_new_vip(self, host: HostRecord, now: float = None) -> str:
        if now is None:
            now = time.time()
        if host.current_vip:
            self._release_vip(host, now)
        key = self.entropy_provider.get_epoch_key(self.coordination_scope)
        lane = lanes_from_key(self.available_vips, self.fleet_size, key)[self._replica_index()]
        vip = self._pick_in_lane(host, lane, now)
        self._allocate_vip(host, vip)
        return vip


class DriftingLanePool(_InstrumentedPool):
    """
    Proposed strategy. Lanes drift by swaps_per_epoch key-derived swaps per
    epoch. An address that entered this lane in epoch e is unavailable here
    until epoch_start(e) + quarantine_s. Provided quarantine_s is at least the
    longest gap between two mutations of any host (plus clock skew), the
    address's previous owner has mutated off it before this replica can take
    it, so holdings stay disjoint even when replicas mutate asynchronously.
    """

    def _configure(self, swaps_per_epoch: int = 1, quarantine_s: float = 0.0):
        self.swaps_per_epoch = swaps_per_epoch
        self.quarantine_s = quarantine_s
        self.partition = None

    def _ensure_partition(self) -> DriftingPartition:
        if self.partition is None:
            provider = self.entropy_provider
            scope = self.coordination_scope
            self.partition = DriftingPartition(
                self.available_vips, self.fleet_size, self.swaps_per_epoch,
                key_at=lambda e: provider.get_epoch_key_at(scope, e),
            )
        self.partition.advance_to(self.entropy_provider.current_epoch())
        return self.partition

    def choose_new_vip(self, host: HostRecord, now: float = None) -> str:
        if now is None:
            now = time.time()
        if host.current_vip:
            self._release_vip(host, now)
        partition = self._ensure_partition()
        lane = partition.lane(self._replica_index())
        service = self.entropy_provider.service
        blocked = {
            a for a in lane
            if a in partition.transferred_epoch
            and now < service.epoch_start(partition.transferred_epoch[a]) + self.quarantine_s
        }
        vip = self._pick_in_lane(host, lane, now, blocked)
        self._allocate_vip(host, vip)
        return vip


class DeadV2Pool(_InstrumentedPool):
    """
    DEAD v2.0 as implemented in controller/ (VIPPool.configure_lanes, sliding-
    window partition in controller/lanes.py), run unmodified; only the
    counters are added. Unlike the DriftingLanePool prototype, the partition
    depends on the last window_epochs keys only, and each replica reads epoch
    boundaries from the `now` it is given, so clock offsets apply to them.
    """

    def _configure(self, swaps_per_epoch=None, quarantine_s: float = 0.0, window_epochs: int = 120):
        self.configure_lanes(self.fleet_size, epoch_length_s=self.entropy_provider.service.epoch_length,
                             quarantine_s=quarantine_s, swaps_per_epoch=swaps_per_epoch,
                             window_epochs=window_epochs)

    def choose_new_vip(self, host: HostRecord, now: float = None) -> str:
        before = self.reuse_relaxations
        try:
            return VIPPool.choose_new_vip(self, host, now)
        finally:
            self.reuse_violations += self.reuse_relaxations - before

    # The controller's own lane selection and release, not the prototype helpers.
    _pick_in_lane = VIPPool._pick_in_lane
    _release_vip = VIPPool._release_vip


STRATEGIES = {
    "uncoordinated": PublishedPool,
    "dead_v1_1":     PublishedPool,
    "shared_slot":   SharedSlotPool,
    "rotating_lane": RotatingLanePool,
    "drifting_lane": DriftingLanePool,
    "dead_v2":       DeadV2Pool,
}

COORDINATED = {"dead_v1_1", "shared_slot", "rotating_lane", "drifting_lane", "dead_v2"}
