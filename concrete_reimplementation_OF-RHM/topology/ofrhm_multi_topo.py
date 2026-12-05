#!/usr/bin/env python3
"""
Multi-replica OF-RHM testbed for DEAD v2.0 (NET-4; E13 to E19).

    client ── s_edge ── gw ── s_core ──┬── s_int_0 ── h1 .. hm          (replica 0)
                                       ├── s_int_1 ── h(m+1) .. h(2m)   (replica 1)
                                       └── ...
    management (s_mgmt, standalone, 10.10.0.0/24):
        ctl0 .. ctl(k-1)  10.10.0.(r+1)  ryu-manager controller/ofrhm_v2_app.py
        dead              10.10.0.100    DEAD v2.0 (uvicorn)
        root namespace    10.10.0.254    OVS reaches the controllers; the driver
                                         reads /health and /state

s_core is controlled by every replica (OVS multi-controller, EQUAL role);
s_int_r by replica r only. s_edge and s_mgmt are standalone L2 switches.
Backends answer HTTP with their host id (topology/backend_server.py).

Use from an experiment:

    from topology.ofrhm_multi_topo import Testbed
    tb = Testbed(k=5, m=1, pool_cidr="10.0.1.0/24")
    try:
        tb.start(dead_env={...}, replica_env={...})
        ... tb.client.cmd(...), tb.health(r), tb.impair_dead(...)
    finally:
        tb.stop()

or interactively: sudo python3 -m topology.ofrhm_multi_topo --k 2 --m 2
"""

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import urllib.request

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

from shared.v2_stack import host_ip, host_mac  # noqa: E402

MGMT_NET = "10.10.0"
DEAD_IP = f"{MGMT_NET}.100"
DEAD_PORT = 8000
ROOT_IP = f"{MGMT_NET}.254"
OF_PORT = 6633
HEALTH_PORT = 8090
GW_EXT, GW_INT, CLIENT_IP = "192.168.1.1", "10.0.0.254", "192.168.1.10"
STATE_GLOB = "/tmp/ofrhm_vip_state_r*.json"


def ctl_ip(r: int) -> str:
    return f"{MGMT_NET}.{r + 1}"


def run_as_prefix() -> str:
    """
    Run services as the invoking user (os-ken and friends live in that user's
    site-packages, as for the v1.1 experiments), with the project on the path.
    """
    user = os.environ.get("SUDO_USER")
    if not user:
        return f"env PYTHONPATH={shlex.quote(PROJECT_DIR)}"
    site = subprocess.check_output(["sudo", "-u", user, "python3", "-m", "site", "--user-site"],
                                   text=True).strip()
    home = os.path.expanduser(f"~{user}")
    return (f"sudo -u {user} env HOME={home} "
            f"PYTHONPATH={shlex.quote(site + ':' + PROJECT_DIR)}")


def ryu_manager() -> str:
    explicit = os.environ.get("RYU_MANAGER")
    if explicit:
        return explicit
    user = os.environ.get("SUDO_USER")
    if user:
        local = os.path.expanduser(f"~{user}/.local/bin/ryu-manager")
        if os.path.exists(local):
            return local
    found = shutil.which("ryu-manager")
    if found:
        return found
    return f"python3 {os.path.join(PROJECT_DIR, 'tools', 'osken_manager.py')}"


class Testbed:
    def __init__(self, k: int, m: int, pool_cidr: str = "10.0.1.0/24", link_delay: str = None,
                 log_dir: str = "/tmp/ofrhm_v2"):
        self.k, self.m, self.pool_cidr = k, m, pool_cidr
        self.link_delay = link_delay
        self.log_dir = log_dir
        self.net = None
        self.replica_env = {}
        self._as = None

    # -- build ---------------------------------------------------------------

    def build(self):
        from mininet.link import TCLink
        from mininet.net import Mininet
        from mininet.node import Node, OVSSwitch, RemoteController

        os.makedirs(self.log_dir, exist_ok=True)
        for f in os.listdir("/tmp"):
            if f.startswith("ofrhm_vip_state_r"):
                os.remove(os.path.join("/tmp", f))
        net = Mininet(controller=None, switch=OVSSwitch, link=TCLink, build=False,
                      autoSetMacs=False)
        lk = dict(delay=self.link_delay) if self.link_delay else {}

        s_edge = net.addSwitch("s100", protocols="OpenFlow13", failMode="standalone")
        s_core = net.addSwitch("s101", protocols="OpenFlow13", failMode="secure")
        s_mgmt = net.addSwitch("s102", protocols="OpenFlow13", failMode="standalone")
        s_int = [net.addSwitch(f"s{r + 1}", protocols="OpenFlow13", failMode="secure")
                 for r in range(self.k)]

        client = net.addHost("client", ip=f"{CLIENT_IP}/24", defaultRoute=f"via {GW_EXT}")
        gw = net.addHost("gw", ip=None)
        net.addLink(client, s_edge, **lk)
        l_ext = net.addLink(gw, s_edge, **lk)
        l_int = net.addLink(gw, s_core, **lk)
        self._gw_intfs = (l_ext.intf1.name, l_int.intf1.name)

        self.backends = []
        for r in range(self.k):
            net.addLink(s_int[r], s_core, **lk)
            for j in range(self.m):
                i = r * self.m + j
                rip = host_ip(i)
                h = net.addHost(f"h{i + 1}", ip=f"{rip}/24", mac=host_mac(rip),
                                defaultRoute=f"via {GW_INT}")
                net.addLink(h, s_int[r], **lk)
                self.backends.append(h)

        ctls = []
        for r in range(self.k):
            c = net.addHost(f"ctl{r}", ip=f"{ctl_ip(r)}/24")
            net.addLink(c, s_mgmt)
            ctls.append(c)
        dead = net.addHost("dead", ip=f"{DEAD_IP}/24")
        net.addLink(dead, s_mgmt)
        root = Node("root", inNamespace=False)
        l_root = net.addLink(root, s_mgmt)

        net.build()
        root.setIP(f"{ROOT_IP}/24", intf=l_root.intf1)

        controllers = [RemoteController(f"c{r}", ip=ctl_ip(r), port=OF_PORT) for r in range(self.k)]
        s_edge.start([])
        s_mgmt.start([])
        s_core.start(controllers)
        for r in range(self.k):
            s_int[r].start([controllers[r]])

        ext, int_ = self._gw_intfs
        gw.cmd(f"ip addr add {GW_EXT}/24 dev {ext}; ip link set {ext} up")
        gw.cmd(f"ip addr add {GW_INT}/24 dev {int_}; ip link set {int_} up")
        gw.cmd(f"ip route add {self.pool_cidr} dev {int_}")
        gw.cmd("sysctl -w net.ipv4.ip_forward=1")

        self.net, self.client, self.gw, self.dead, self.ctls, self.root = net, client, gw, dead, ctls, root
        self.s_core, self.s_int = s_core, s_int
        self._as = run_as_prefix()
        return self

    # -- services --------------------------------------------------------------

    def _bg(self, node, cmd, log):
        node.cmd(f"cd {PROJECT_DIR} && {cmd} > {os.path.join(self.log_dir, log)} 2>&1 &")

    def start_dead(self, env: dict = None, node=None, port: int = DEAD_PORT, tag="dead"):
        node = node or self.dead
        env_s = " ".join(f"{k}={shlex.quote(str(v))}" for k, v in (env or {}).items())
        self._bg(node, f"{self._as} {env_s} python3 -m uvicorn dead.server:app "
                       f"--host 0.0.0.0 --port {port} --log-level warning", f"{tag}.log")
        self._wait_http(f"http://{node.IP()}:{port}/status", 15, f"{tag} did not start")

    def start_backends(self):
        for h in self.backends:
            hid = h.name
            self._bg(h, f"python3 topology/backend_server.py {hid} 80", f"backend_{hid}.log")
            if shutil.which("iperf3"):
                h.cmd("iperf3 -s -D")
            h.cmd(f"ping -c1 -W1 {GW_INT} > /dev/null")

    def start_dns(self, count_file: str = None):
        env = f"OFRHM_STATE_GLOB={shlex.quote(STATE_GLOB)}"
        if count_file:
            env += f" OFRHM_DNS_COUNT_FILE={shlex.quote(count_file)}"
        self._bg(self.gw, f"{self._as} {env} python3 controller/dns_server.py 8080", "dns.log")

    def replica_env_for(self, r: int, env: dict) -> dict:
        out = dict(OFRHM_REPLICA_INDEX=r, OFRHM_HOSTS_COUNT=self.m, OFRHM_POOL_CIDR=self.pool_cidr,
                   OFRHM_DEAD_URL=f"http://{DEAD_IP}:{DEAD_PORT}", OFRHM_HEALTH_PORT=HEALTH_PORT,
                   OFRHM_HEALTH_HOST="0.0.0.0", OFRHM_FLEET_SIZE=self.k)
        out.update(env or {})
        if "OFRHM_COSTMETER" in out:
            out["OFRHM_COSTMETER"] = str(out["OFRHM_COSTMETER"]).format(r=r)
        return out

    def start_replica(self, r: int, env: dict = None):
        e = self.replica_env_for(r, env)
        self.replica_env[r] = e
        env_s = " ".join(f"{k}={shlex.quote(str(v))}" for k, v in e.items())
        # The listen host makes each replica's command line unique: Mininet hosts
        # share one PID namespace, so kill_replica must not match the others.
        self._bg(self.ctls[r], f"{self._as} {env_s} {ryu_manager()} --ofp-listen-host {ctl_ip(r)} "
                               f"--ofp-tcp-listen-port {OF_PORT} controller/ofrhm_v2_app.py",
                 f"replica{r}.log")

    def start_replicas(self, env: dict = None, per_replica: dict = None, timeout_s: float = 30):
        for r in range(self.k):
            e = dict(env or {})
            e.update((per_replica or {}).get(r, {}))
            self.start_replica(r, e)
        for r in range(self.k):
            self._wait_http(f"http://{ctl_ip(r)}:{HEALTH_PORT}/state", timeout_s,
                            f"replica {r} did not start (see {self.log_dir}/replica{r}.log)",
                            any_status=True)
        self.wait_connected(timeout_s)

    def start(self, dead_env=None, replica_env=None, per_replica=None, dns_count_file=None):
        if self.net is None:
            self.build()
        self.start_dead(dead_env)
        self.start_backends()
        self.start_dns(dns_count_file)
        self.start_replicas(replica_env, per_replica)
        return self

    def kill_replica(self, r: int, sig: str = "TERM"):
        self.ctls[r].cmd(f"pkill -{sig} -f 'ofp-listen-host {ctl_ip(r)} '")

    def stop(self):
        if self.net is None:
            return
        for c in self.ctls:
            c.cmd(f"pkill -f 'ofp-tcp-listen-port {OF_PORT}'")
        for node in [self.dead, self.gw] + self.backends:
            node.cmd("pkill -f 'uvicorn dead.server' ; pkill -f dns_server.py ; "
                     "pkill -f backend_server.py ; pkill iperf3")
        self.net.stop()
        self.net = None

    # -- observation -----------------------------------------------------------

    @staticmethod
    def _wait_http(url, timeout_s, err, any_status=False):
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            try:
                urllib.request.urlopen(url, timeout=1)
                return
            except urllib.error.HTTPError:
                if any_status:
                    return
            except Exception:
                pass
            time.sleep(0.25)
        raise RuntimeError(err)

    def _get(self, r, path):
        try:
            with urllib.request.urlopen(f"http://{ctl_ip(r)}:{HEALTH_PORT}{path}", timeout=1) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            return json.load(e)

    def health(self, r: int) -> dict:
        return self._get(r, "/health")

    def state(self, r: int) -> dict:
        return self._get(r, "/state")

    def post(self, r: int, path: str):
        req = urllib.request.Request(f"http://{ctl_ip(r)}:{HEALTH_PORT}{path}", method="POST")
        with urllib.request.urlopen(req, timeout=2) as resp:
            return json.load(resp)

    def wait_connected(self, timeout_s=30):
        """Every switch with controllers has all of them connected."""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            out = subprocess.run(["ovs-vsctl", "--format=json", "--columns=is_connected",
                                  "list", "controller"], capture_output=True, text=True).stdout
            try:
                rows = json.loads(out)["data"]
                if rows and all(row[0] is True for row in rows):
                    return
            except Exception:
                pass
            time.sleep(0.5)
        raise RuntimeError("controllers did not all connect")

    def flow_count(self, switch="s101") -> int:
        out = subprocess.run(["ovs-ofctl", "-O", "OpenFlow13", "dump-flows", switch],
                             capture_output=True, text=True).stdout
        return max(0, len(out.strip().splitlines()) - 1)

    def pids(self) -> dict:
        """PIDs of the processes the cost experiments sample."""
        def pgrep(pattern):
            out = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True).stdout
            return [int(p) for p in out.split()]
        return dict(replicas=pgrep("ofrhm_v2_app.py"), dead=pgrep("uvicorn dead.server"),
                    ovs=pgrep("ovs-vswitchd"), dns=pgrep("dns_server.py"))

    # -- impairment (E18) ---------------------------------------------------------

    def impair_dead(self, replica: int = None, drop: bool = False, delay_ms: int = 0,
                    loss_pct: float = 0):
        """
        Impair DEAD as seen by one replica (iptables, drop only) or by all
        (netem on DEAD's interface). Call clear_dead() to undo.
        """
        intf = self.dead.defaultIntf().name
        if replica is not None:
            if not drop:
                raise ValueError("per-replica impairment supports drop only")
            self.dead.cmd(f"iptables -A INPUT -s {ctl_ip(replica)} -p tcp --dport {DEAD_PORT} -j DROP")
            return
        if drop:
            self.dead.cmd(f"iptables -A INPUT -p tcp --dport {DEAD_PORT} -j DROP")
        if delay_ms or loss_pct:
            spec = (f"delay {delay_ms}ms " if delay_ms else "") + (f"loss {loss_pct}%" if loss_pct else "")
            self.dead.cmd(f"tc qdisc replace dev {intf} root netem {spec}")

    def clear_dead(self):
        intf = self.dead.defaultIntf().name
        self.dead.cmd("iptables -F INPUT")
        self.dead.cmd(f"tc qdisc del dev {intf} root 2>/dev/null")


def main():
    p = argparse.ArgumentParser(description="Multi-replica OF-RHM v2 testbed (interactive)")
    p.add_argument("--k", type=int, default=2)
    p.add_argument("--m", type=int, default=2)
    p.add_argument("--pool-cidr", default="10.0.1.0/24")
    p.add_argument("--mode", default="lanes", choices=["none", "slot", "lanes"])
    p.add_argument("--lease", action="store_true")
    p.add_argument("--interval", type=float, default=30)
    args = p.parse_args()
    from mininet.cli import CLI
    from mininet.log import setLogLevel
    setLogLevel("info")
    env = dict(OFRHM_ENTROPY_PROVIDER="dead", OFRHM_COORDINATION_MODE=args.mode,
               OFRHM_MUTATION_INTERVAL=args.interval, OFRHM_EPOCH_LENGTH=args.interval)
    if args.lease:
        env["OFRHM_LANE_ASSIGNMENT"] = "lease"
    tb = Testbed(args.k, args.m, args.pool_cidr)
    try:
        tb.start(dead_env=dict(DEAD_EPOCH_LENGTH_S=args.interval, DEAD_LEASE_FRESH="1"), replica_env=env)
        CLI(tb.net)
    finally:
        tb.stop()


if __name__ == "__main__":
    main()
