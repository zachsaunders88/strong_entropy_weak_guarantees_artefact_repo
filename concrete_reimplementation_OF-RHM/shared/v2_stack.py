"""
DEAD v2.0 stack for the concrete controller (controller/ofrhm_v2_app.py),
kept free of os-ken so it can be tested without a switch.

Configured from the environment, one controller replica per process:

  OFRHM_REPLICA_INDEX       r, 0-based; names the state file, flow cookie and hosts
  OFRHM_HOSTS_COUNT         m, hosts this replica manages
  OFRHM_HOST_OFFSET         first host index (default r * m); host i has rIP
                            10.0.0.(i+1) and MAC host_mac(rIP)
  OFRHM_POOL_CIDR           vIP pool
  OFRHM_POOL_SIZE           use only the first n addresses of the pool (E19)
  OFRHM_ENTROPY_PROVIDER    csprng | dead | prng
  OFRHM_DEAD_URL
  OFRHM_MUTATION_INTERVAL   I, seconds
  OFRHM_MUTATION_JITTER     R, seconds (default I/4; 0 = legacy shared poll)
  OFRHM_MUTATION_OFF        1: place hosts once and never mutate (B0)
  OFRHM_REUSE_TIMEOUT       seconds
  OFRHM_COORDINATION_MODE   none | slot | lanes
  OFRHM_LANE_ASSIGNMENT     static | lease
  OFRHM_FLEET_SIZE          lane count
  OFRHM_COORDINATION_SCOPE
  OFRHM_EPOCH_LENGTH        must match DEAD_EPOCH_LENGTH_S
  OFRHM_QUARANTINE, OFRHM_SWAPS, OFRHM_CLOCK_SKEW, OFRHM_DRIFT_WINDOW,
  OFRHM_EXPECTED_SECRET_ID, OFRHM_STARTUP_TIMEOUT
  OFRHM_HEALTH_PORT         serve /health, /state, POST /restore and /leave
                            (0 = off) on OFRHM_HEALTH_HOST (default 127.0.0.1)
  OFRHM_COSTMETER           JSONL path for cost records (shared/costmeter.py)
"""

import json
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Callable, List, Optional

from shared import costmeter
from shared.v2.health import DeadHealth
from shared.v2.membership import LaneLease
from shared.v2.mutation import MAX_POLL_GAP_S, MutationScheduler
from shared.v2.vip_allocator import (DeadEntropyProvider, HostRecord, SecretsProvider,
                                     VIPPool, WeakBootProvider)
from shared.v2.wiring import build_vip_pool, mutation_jitter_s

# Defaults of shared/v2/config.py VIPConfig (test_v2_stack checks they agree).
VIP_DEFAULTS = dict(
    entropy_source="std_random", dead_server_url="http://127.0.0.1:8000", reuse_timeout_s=60,
    coordination_scope=None, replica_id=None, coordination_mode="lanes",
    lane_assignment="static", fleet_size=None, epoch_length_s=30.0, swaps_per_epoch=None,
    drift_window_epochs=120, max_clock_skew_s=0.5, quarantine_s=None, startup_timeout_s=10.0,
    mutation_jitter_s=None, expected_secret_id=None,
)


def _env(name, default=None, cast=str, env=None):
    env = os.environ if env is None else env
    v = env.get(name)
    if v is None or v == "":
        return default
    return cast(v)


def load_config(env=None) -> SimpleNamespace:
    """VIPConfig-shaped namespace plus the concrete-only settings."""
    g = lambda n, d=None, c=str: _env(n, d, c, env)
    r = g("OFRHM_REPLICA_INDEX", 0, int)
    m = g("OFRHM_HOSTS_COUNT", 3, int)
    mode = g("OFRHM_COORDINATION_MODE", "none")
    lease = g("OFRHM_LANE_ASSIGNMENT", "static")
    coordinated = mode != "none"
    cfg = SimpleNamespace(**VIP_DEFAULTS)
    cfg.__dict__.update(
        pool_cidr=g("OFRHM_POOL_CIDR", "10.0.1.0/24"),
        mutation_interval=g("OFRHM_MUTATION_INTERVAL", 30.0, float),
        reuse_timeout_s=g("OFRHM_REUSE_TIMEOUT", 60, int),
        entropy_source=g("OFRHM_ENTROPY_PROVIDER", "csprng"),
        dead_server_url=g("OFRHM_DEAD_URL", "http://127.0.0.1:8000"),
        coordination_mode=mode if coordinated else "lanes",
        lane_assignment=lease,
        # Static lanes and the v1.1 slot need replica_id; leasing must not have one.
        replica_id=str(r) if coordinated and lease == "static" else None,
        coordination_scope=g("OFRHM_COORDINATION_SCOPE", "ofrhm-net") if coordinated else None,
        fleet_size=g("OFRHM_FLEET_SIZE", None, int) if coordinated else None,
        epoch_length_s=g("OFRHM_EPOCH_LENGTH", 30.0, float),
        quarantine_s=g("OFRHM_QUARANTINE", None, float),
        swaps_per_epoch=g("OFRHM_SWAPS", None, float),
        drift_window_epochs=g("OFRHM_DRIFT_WINDOW", 120, int),
        max_clock_skew_s=g("OFRHM_CLOCK_SKEW", 0.5, float),
        expected_secret_id=g("OFRHM_EXPECTED_SECRET_ID"),
        startup_timeout_s=g("OFRHM_STARTUP_TIMEOUT", 10.0, float),
        mutation_jitter_s=g("OFRHM_MUTATION_JITTER", None, float),
        # concrete-only
        replica_index=r,
        hosts_count=m,
        host_offset=g("OFRHM_HOST_OFFSET", r * m, int),
        pool_size=g("OFRHM_POOL_SIZE", None, int),
        mutation_off=g("OFRHM_MUTATION_OFF", "0") in ("1", "true", "True"),
        health_port=g("OFRHM_HEALTH_PORT", 0, int),
        health_host=g("OFRHM_HEALTH_HOST", "127.0.0.1"),
        state_file=g("OFRHM_STATE_FILE", f"/tmp/ofrhm_vip_state_r{r}.json"),
        # Delay between the barrier for a Case 1 install and releasing the first
        # packet: OVS updates its kernel megaflows a few ms after the rule change.
        install_settle_s=g("OFRHM_INSTALL_SETTLE_MS", 10.0, float) / 1000,
    )
    if coordinated and lease == "lease":
        cfg.coordination_mode = "lanes"
    return cfg


def host_ip(index: int) -> str:
    return f"10.0.0.{index + 1}"


def host_mac(rip: str) -> str:
    """Deterministic MAC for a backend rIP; the topology assigns the same."""
    a, b, c, d = (int(x) for x in rip.split("."))
    return "02:00:%02x:%02x:%02x:%02x" % (a, b, c, d)


# ---------------------------------------------------------------------------
# Instrumented pieces
# ---------------------------------------------------------------------------

def draw_purpose(context) -> str:
    """poll (wake cap), fire (next deadline's J), restore, or pick (address choice: host id)."""
    head = (context or "").split("|", 1)[0]
    if head in ("poll", "restore"):
        return head
    if head.startswith("fire:"):
        return "fire"
    return "pick" if head else "none"


class MeteredDeadProvider(DeadEntropyProvider):
    """DeadEntropyProvider that reports every HTTP call to a CostMeter."""

    def __init__(self, server_url, health=None, meter=costmeter.NULL):
        super().__init__(server_url=server_url, health=health)
        self.meter = meter

    def _get_json(self, path, params, timeout):
        t0 = time.perf_counter()
        ok = False
        try:
            body = super()._get_json(path, params, timeout)
            ok = True
            return body
        finally:
            self.meter.dead_call(path, time.perf_counter() - t0, ok)
            if path == "/entropy_int":
                # E13's request mix: per-mutation draws (fire, pick) versus per-replica (poll).
                self.meter.inc(f"draw:{draw_purpose(params.get('context'))}")

    def _lease_post(self, path, params):
        t0 = time.perf_counter()
        ok = False
        try:
            body = super()._lease_post(path, params)
            ok = True
            return body
        finally:
            self.meter.dead_call(path, time.perf_counter() - t0, ok)


class NetworkVIPPool(VIPPool):
    """VIPPool that can be cut to n addresses and reports withdrawals."""
    pool_size: Optional[int] = None
    on_withdraw: Optional[Callable] = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.pool_size is not None:
            if self.pool_size > len(self.available_vips):
                raise ValueError(f"pool has {len(self.available_vips)} addresses, "
                                 f"OFRHM_POOL_SIZE asks for {self.pool_size}")
            self.available_vips = self.available_vips[:self.pool_size]

    def withdraw_host(self, host, now):
        old = host.current_vip
        super().withdraw_host(host, now)
        if old and self.on_withdraw is not None:
            self.on_withdraw(host, old)


class NetworkScheduler(MutationScheduler):
    """MutationScheduler that tells the controller about each mutation and times it."""

    def __init__(self, *args, on_mutation=None, meter=costmeter.NULL, **kwargs):
        super().__init__(*args, **kwargs)
        self.on_mutation = on_mutation
        self.meter = meter
        self.mutations = 0

    def mutate_host_at(self, host, now=None):
        old = host.current_vip
        self.meter.begin()
        t0 = time.perf_counter()
        super().mutate_host_at(host, now)
        alloc_s = time.perf_counter() - t0
        acc = self.meter.end()
        new = host.current_vip
        rec = dict(host=host.host_id, old=old, new=new, ok=new is not None and new != old,
                   alloc_s=alloc_s, dead_s=acc["dead_s"], dead_calls=acc["dead_calls"],
                   local_s=max(0.0, alloc_s - acc["dead_s"]))
        if rec["ok"]:
            self.mutations += 1
            rec["seq"] = self.mutations
            if self.on_mutation is not None:
                with self.meter.timed(rec, "network_s"):
                    self.on_mutation(host, old, new, rec)
        rec["total_s"] = time.perf_counter() - t0
        self.meter.emit("mutation", **rec)


def make_provider(cfg, health, meter):
    name = cfg.entropy_source
    if name == "dead":
        return MeteredDeadProvider(cfg.dead_server_url, health=health, meter=meter)
    if name == "csprng":
        return SecretsProvider()
    if name == "prng":
        return WeakBootProvider()
    raise ValueError(f"Unknown entropy provider {name!r}")


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

class Stack:
    """Pool, hosts, scheduler, lease and health for one replica."""

    def __init__(self, cfg, on_mutation=None, on_withdraw=None, meter=None):
        self.cfg = cfg
        self.meter = meter or costmeter.from_env(dict(replica=cfg.replica_index))
        self.health = DeadHealth()
        self.provider = make_provider(cfg, self.health, self.meter)
        pool_cls = type("ReplicaPool", (NetworkVIPPool,),
                        dict(pool_size=cfg.pool_size, on_withdraw=staticmethod(on_withdraw)
                             if on_withdraw else None))
        self.pool = build_vip_pool(cfg, self.provider, pool_cls=pool_cls)
        self.hosts: List[HostRecord] = []
        for i in range(cfg.host_offset, cfg.host_offset + cfg.hosts_count):
            self.hosts.append(HostRecord(host_id=f"h{i + 1}", name=f"host-{i + 1}",
                                         real_ip=host_ip(i), subnet_id="internal",
                                         mutation_interval_s=cfg.mutation_interval))
        self.lease = None
        if cfg.lane_assignment == "lease" and cfg.coordination_scope:
            self.lease = LaneLease(self.provider, self.pool, poll_gap_s=MAX_POLL_GAP_S,
                                   health=self.health)
        self.scheduler = NetworkScheduler(
            self.pool, self.hosts, health=self.health, lease=self.lease,
            startup_timeout_s=cfg.startup_timeout_s, mutation_jitter_s=mutation_jitter_s(cfg),
            on_mutation=on_mutation, meter=self.meter)
        if self.lease is not None:
            self.lease.on_fork = lambda now, reason: self.scheduler.request_restore(reason)
        self._http = None

    def start(self):
        """Place hosts, then start mutating (unless mutation is off)."""
        if self.lease is not None:
            self.lease.tick(time.time(), self.hosts)
        for host in self.hosts:
            try:
                self.pool.assign_initial_vip(host)
            except Exception:
                # Under lanes the scheduler retries unplaced hosts every poll.
                pass
        if not self.cfg.mutation_off:
            self.scheduler.start()
        try:
            signal.signal(signal.SIGUSR1, lambda s, f: self.scheduler.request_restore("hook"))
        except ValueError:
            pass                           # not the main thread
        if self.cfg.health_port:
            self._http = serve_health(self, self.cfg.health_port, self.cfg.health_host)

    def leave(self):
        """Clean leave: stop mutating, withdraw every host, return the lane."""
        self.scheduler.running = False
        now = time.time()
        if self.lease is not None:
            self.lease.release(now, self.hosts)
        else:
            for host in self.hosts:
                self.pool.withdraw_host(host, now)

    def state(self) -> dict:
        return dict(
            replica=self.cfg.replica_index,
            hosts={h.name: dict(host_id=h.host_id, real_ip=h.real_ip, current_vip=h.current_vip)
                   for h in self.hosts},
            mutation_interval_s=self.cfg.mutation_interval,
            entropy_provider=self.cfg.entropy_source,
            coordination=self.cfg.coordination_mode if self.cfg.coordination_scope else "none",
        )

    def health_snapshot(self) -> dict:
        extra = dict(mutations=self.scheduler.mutations,
                     reuse_relaxations=getattr(self.pool, "reuse_relaxations", 0),
                     coordination_split=getattr(self.pool, "coordination_split", None))
        if self.lease is not None:
            extra["lease"] = self.lease.snapshot()
        return self.health.snapshot(extra)


def write_state(stack: Stack, path: str):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(stack.state(), f)
    os.replace(tmp, path)


def serve_health(stack: Stack, port: int, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.startswith("/health"):
                snap = stack.health_snapshot()
                self._send(200 if snap["status"] == "healthy" else 503, snap)
            elif self.path.startswith("/state"):
                self._send(200, stack.state())
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path.startswith("/restore"):
                stack.scheduler.request_restore("hook")
                self._send(200, {"restore": "requested"})
            elif self.path.startswith("/leave"):
                stack.leave()
                self._send(200, {"left": True})
            else:
                self._send(404, {"error": "not found"})

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
