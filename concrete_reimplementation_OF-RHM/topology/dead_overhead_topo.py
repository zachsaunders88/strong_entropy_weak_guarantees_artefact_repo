#!/usr/bin/env python3
"""
CLO-7 Part B topology: 3 hosts on 1 OVS switch.

  replica-a (10.0.0.10)
  replica-b (10.0.0.11)        s1 (OVSSwitch, OpenFlow13)
  dead-host (10.0.0.100)

Phase 1: 100 sequential /epoch_key requests from replica-a, capture
         per-request latency (network overhead vs Part A localhost).
Phase 2: tc netem 100% loss on dead-host interface; the 51st request
         from replica-a is expected to raise RuntimeError (fail-loud).
Phase 3: remove tc rule; replica-a should recover on the next request.
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mininet.topo import Topo
from mininet.net import Mininet
from mininet.node import OVSSwitch
from mininet.link import TCLink
from mininet.log import setLogLevel, info

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class DeadOverheadTopo(Topo):
    def build(self, **kwargs):
        s1 = self.addSwitch("s1", cls=OVSSwitch, protocols="OpenFlow13",
                            failMode="standalone")
        a = self.addHost("repA", ip="10.0.0.10/24")
        b = self.addHost("repB", ip="10.0.0.11/24")
        d = self.addHost("dead", ip="10.0.0.100/24")
        for h in (a, b, d):
            self.addLink(h, s1, cls=TCLink)


def _fetch_request_script():
    """A small Python script that runs inside a Mininet host. Issues N
    sequential /epoch_key requests and prints one JSON dict per line."""
    return r"""
import json, sys, time, requests
url, n = sys.argv[1], int(sys.argv[2])
out = []
for i in range(n):
    t0 = time.perf_counter()
    try:
        r = requests.get(url, params={'scope': 'clo7-net', 'epoch_id': str(i)}, timeout=2)
        latency_ms = (time.perf_counter() - t0) * 1000.0
        out.append({'i': i, 'ok': True, 'latency_ms': latency_ms, 'status': r.status_code})
    except Exception as e:
        latency_ms = (time.perf_counter() - t0) * 1000.0
        out.append({'i': i, 'ok': False, 'error': type(e).__name__, 'latency_ms': latency_ms})
print(json.dumps(out))
"""


def run():
    setLogLevel("info")
    topo = DeadOverheadTopo()
    net = Mininet(topo=topo, switch=OVSSwitch, link=TCLink,
                  controller=None, autoSetMacs=True)
    net.start()
    # Make sure s1 has no controller and uses normal L2 learning
    net.get("s1").cmd("ovs-ofctl -O OpenFlow13 mod-port s1 1 up")

    repA = net.get("repA")
    repB = net.get("repB")
    dead = net.get("dead")

    results = {
        "phase1_latency_ms": [],
        "phase2_partition_results": [],
        "phase3_recovery_results": [],
        "dead_intf": None,
    }

    # Start DEAD on dead-host
    dead.cmd(
        f"cd {PROJECT_DIR} && "
        f"python3 -m uvicorn dead.server:app "
        f"--host 10.0.0.100 --port 8000 > /tmp/dead_clo7B.log 2>&1 &"
    )
    time.sleep(4)

    # Verify reachability
    pong = repA.cmd("curl -s --max-time 2 http://10.0.0.100:8000/status")
    info(f"*** Reachability check: {pong[:80]}\n")

    script_path = "/tmp/clo7_fetch.py"
    with open(script_path, "w") as f:
        f.write(_fetch_request_script())

    # --- Phase 1: 100 sequential requests
    info("*** Phase 1: 100 sequential /epoch_key requests from repA\n")
    raw = repA.cmd(f"python3 {script_path} http://10.0.0.100:8000/epoch_key 100")
    import json
    try:
        out = json.loads(raw.strip().splitlines()[-1])
        results["phase1_latency_ms"] = [r["latency_ms"] for r in out if r["ok"]]
        results["phase1_failures"] = sum(1 for r in out if not r["ok"])
    except Exception as e:
        info(f"*** Phase 1 parse error: {e}; raw={raw[:200]}\n")

    # --- Phase 2: partition (tc netem 100% loss on dead's interface)
    intf_name = dead.intf().name
    results["dead_intf"] = intf_name
    info(f"*** Phase 2: apply 100% loss to {intf_name}\n")
    dead.cmd(f"tc qdisc add dev {intf_name} root netem loss 100%")
    time.sleep(1)
    raw = repA.cmd(f"python3 {script_path} http://10.0.0.100:8000/epoch_key 3")
    try:
        out = json.loads(raw.strip().splitlines()[-1])
        results["phase2_partition_results"] = out
        results["phase2_all_failed"] = all((not r["ok"]) for r in out)
    except Exception as e:
        info(f"*** Phase 2 parse error: {e}; raw={raw[:200]}\n")

    # --- Phase 3: remove partition
    info(f"*** Phase 3: remove tc netem rule\n")
    dead.cmd(f"tc qdisc del dev {intf_name} root")
    time.sleep(1)
    raw = repA.cmd(f"python3 {script_path} http://10.0.0.100:8000/epoch_key 3")
    try:
        out = json.loads(raw.strip().splitlines()[-1])
        results["phase3_recovery_results"] = out
        results["phase3_all_ok"] = all(r["ok"] for r in out)
    except Exception as e:
        info(f"*** Phase 3 parse error: {e}; raw={raw[:200]}\n")

    # Cleanup
    dead.cmd("pkill -f 'uvicorn dead.server' 2>/dev/null")
    net.stop()
    return results
