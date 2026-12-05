"""Unit tests for ResilientVIPPool — verify S5 silent-fallback semantics."""

import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shared.vip_allocator import (
    ResilientVIPPool, VIPPool, HostRecord,
    EntropyProvider, StandardRandomProvider,
)


class FaultyProvider(EntropyProvider):
    """Always raises — simulates dead DEAD daemon for S5 testing."""
    def choice(self, seq, **kwargs):
        raise RuntimeError("entropy source unavailable")


def _make_host(host_id="h1"):
    return HostRecord(
        host_id=host_id, name=host_id, real_ip="10.0.0.1",
        subnet_id="internal", mutation_interval_s=1,
    )


def test_resilient_pool_falls_back_silently_on_provider_failure():
    pool = ResilientVIPPool(
        pool_cidr="10.0.1.0/28",
        reuse_timeout_s=60,
        entropy_provider=FaultyProvider(),
    )
    host = _make_host()
    pool.assign_initial_vip(host)
    # initial vIP will have already triggered fallback once
    assert pool.fallback_active is True
    assert pool.fallback_count == 1
    vip = pool.choose_new_vip(host)
    assert vip is not None
    assert pool.fallback_count == 2


def test_resilient_pool_does_not_engage_fallback_when_provider_healthy():
    pool = ResilientVIPPool(
        pool_cidr="10.0.1.0/28",
        reuse_timeout_s=60,
        entropy_provider=StandardRandomProvider(),
    )
    host = _make_host()
    pool.assign_initial_vip(host)
    vip = pool.choose_new_vip(host)
    assert vip is not None
    assert pool.fallback_active is False
    assert pool.fallback_count == 0


def test_standard_vippool_propagates_provider_failure():
    """Sanity check: the fail-loud baseline behaves as documented."""
    pool = VIPPool(
        pool_cidr="10.0.1.0/28",
        reuse_timeout_s=60,
        entropy_provider=FaultyProvider(),
    )
    host = _make_host()
    with pytest.raises(RuntimeError, match="entropy source unavailable"):
        pool.assign_initial_vip(host)
