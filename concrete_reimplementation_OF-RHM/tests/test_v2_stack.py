"""shared/v2_stack.py: config, assembly, and two replicas against a live DEAD v2.0."""

import json
import socket
import threading
import time

import pytest

from shared import costmeter
from shared.v2_stack import VIP_DEFAULTS, Stack, host_mac, load_config, write_state


def test_defaults_match_vipconfig():
    from shared.v2.config import VIPConfig
    fields = getattr(VIPConfig, "model_fields", None) or VIPConfig.__fields__
    for name, value in VIP_DEFAULTS.items():
        assert name in fields, name
        assert fields[name].default == value, name


def test_config_modes():
    none = load_config({"OFRHM_REPLICA_INDEX": "2", "OFRHM_HOSTS_COUNT": "4"})
    assert none.coordination_scope is None and none.replica_id is None
    assert none.host_offset == 8 and none.state_file.endswith("_r2.json")
    static = load_config({"OFRHM_COORDINATION_MODE": "lanes", "OFRHM_FLEET_SIZE": "5",
                          "OFRHM_REPLICA_INDEX": "1"})
    assert static.replica_id == "1" and static.coordination_scope
    leased = load_config({"OFRHM_COORDINATION_MODE": "lanes", "OFRHM_LANE_ASSIGNMENT": "lease",
                          "OFRHM_FLEET_SIZE": "8"})
    assert leased.replica_id is None and leased.lane_assignment == "lease"
    slot = load_config({"OFRHM_COORDINATION_MODE": "slot", "OFRHM_ENTROPY_PROVIDER": "dead"})
    assert slot.coordination_mode == "slot" and slot.replica_id == "0"


def test_host_mac_is_deterministic():
    assert host_mac("10.0.0.17") == "02:00:0a:00:00:11"


def test_pool_size_cuts_the_pool():
    cfg = load_config({"OFRHM_POOL_CIDR": "10.0.1.0/24", "OFRHM_POOL_SIZE": "9"})
    stack = Stack(cfg, meter=costmeter.NULL)
    assert len(stack.pool.available_vips) == 9


def test_uncoordinated_csprng_stack_mutates_and_reports(tmp_path):
    cfg = load_config({"OFRHM_MUTATION_INTERVAL": "0.2", "OFRHM_MUTATION_JITTER": "0.05",
                       "OFRHM_REUSE_TIMEOUT": "0", "OFRHM_HOSTS_COUNT": "2"})
    seen = []
    meter = costmeter.CostMeter(str(tmp_path / "cost.jsonl"), every_s=0)
    stack = Stack(cfg, on_mutation=lambda h, o, n, rec: seen.append((h.host_id, o, n)), meter=meter)
    stack.start()
    time.sleep(1.5)
    stack.scheduler.running = False
    assert len(seen) >= 4
    recs = [json.loads(l) for l in open(tmp_path / "cost.jsonl")]
    muts = [r for r in recs if r["type"] == "mutation" and r["ok"]]
    assert muts and all(r["dead_calls"] == 0 for r in muts)
    write_state(stack, str(tmp_path / "state.json"))
    assert set(json.load(open(tmp_path / "state.json"))["hosts"]) == {"host-1", "host-2"}


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def dead_url():
    uvicorn = pytest.importorskip("uvicorn")
    from shared.v2.dead.server import app
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    # A cold first run (compiling FastAPI and shared.v2) can take a while; fail
    # here rather than let the replicas time out on an absent DEAD.
    deadline = time.time() + 30
    import requests
    while True:
        try:
            requests.get(f"http://127.0.0.1:{port}/status", timeout=0.5).raise_for_status()
            break
        except Exception:
            if time.time() > deadline:
                server.should_exit = True
                pytest.fail("DEAD did not start within 30 s")
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True


def test_two_static_lane_replicas_never_collide(dead_url, tmp_path):
    stacks, withdrawn = [], []
    for r in range(2):
        cfg = load_config({
            "OFRHM_REPLICA_INDEX": str(r), "OFRHM_HOSTS_COUNT": "3",
            "OFRHM_POOL_CIDR": "10.0.1.0/27", "OFRHM_ENTROPY_PROVIDER": "dead",
            "OFRHM_DEAD_URL": dead_url, "OFRHM_COORDINATION_MODE": "lanes",
            "OFRHM_FLEET_SIZE": "2", "OFRHM_MUTATION_INTERVAL": "0.5",
            "OFRHM_REUSE_TIMEOUT": "1", "OFRHM_CLOCK_SKEW": "0",
        })
        meter = costmeter.CostMeter(str(tmp_path / f"cost{r}.jsonl"), every_s=0)
        stacks.append(Stack(cfg, on_withdraw=lambda h, old: withdrawn.append(h.host_id),
                            meter=meter))
    for s in stacks:
        s.start()
    end = time.time() + 4
    while time.time() < end:
        held = [h.current_vip for s in stacks for h in s.hosts if h.current_vip]
        assert len(held) == len(set(held))
        time.sleep(0.02)
    for s in stacks:
        s.scheduler.running = False
    assert all(s.scheduler.mutations > 0 for s in stacks)
    recs = [json.loads(l) for l in open(tmp_path / "cost0.jsonl")]
    muts = [r for r in recs if r["type"] == "mutation" and r["ok"]]
    assert muts and max(r["dead_calls"] for r in muts) >= 1
    stacks[0].leave()
    assert {f"h{i}" for i in (1, 2, 3)} <= set(withdrawn)


def test_draw_purpose():
    from shared.v2_stack import draw_purpose
    assert draw_purpose("poll|abc") == "poll"
    assert draw_purpose("fire:h3") == "fire"
    assert draw_purpose("h3|tag") == "pick" and draw_purpose("h3") == "pick"
    assert draw_purpose("restore") == "restore" and draw_purpose(None) == "none"
