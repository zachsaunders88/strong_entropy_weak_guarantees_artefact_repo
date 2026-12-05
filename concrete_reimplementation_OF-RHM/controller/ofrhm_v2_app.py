#!/usr/bin/env python3
"""
OF-RHM controller on the DEAD v2.0 stack (os-ken, OpenFlow 1.3).

One process is one controller replica. Several replicas can share a switch
(OVS multi-controller, EQUAL role), so unlike controller/ofrhm_app.py this app
does not forward by packet-in:

  - every switch gets priority 0 NORMAL (OVS L2 learning), installed
    identically by every replica;
  - ARP for a pool address and IPv4 to a pool address go to the controllers
    (priority 5); a replica answers or installs rules only for vIPs it holds
    and ignores the rest, so a vIP held by two replicas (S2) shows up as two
    replicas installing the same match, the later one winning;
  - its flows carry cookie COOKIE_BASE | replica index, so a mutation deletes
    only this replica's rules.

ofrhm_app.py is kept unchanged for the published network results (v1.1).
Configuration: environment, see shared/v2_stack.py. Run with
  OFRHM_REPLICA_INDEX=0 ... ryu-manager --ofp-tcp-listen-port 6633 controller/ofrhm_v2_app.py
"""

import ipaddress
import os
import sys
import threading
import time

try:
    from os_ken.base import app_manager
    from os_ken.controller import ofp_event
    from os_ken.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, set_ev_cls
    from os_ken.ofproto import ofproto_v1_3
    from os_ken.lib.packet import packet, ethernet, arp, ipv4, ether_types
    AppBase = app_manager.OSKenApp
except ImportError:
    from ryu.base import app_manager
    from ryu.controller import ofp_event
    from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, set_ev_cls
    from ryu.ofproto import ofproto_v1_3
    from ryu.lib.packet import packet, ethernet, arp, ipv4, ether_types
    AppBase = app_manager.RyuApp

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from shared.logger import setup_logger  # noqa: E402
from shared.v2_stack import Stack, host_mac, load_config, write_state  # noqa: E402

logger = setup_logger("ofrhm_v2")

COOKIE_BASE = 0x0F5A0000
COOKIE_MASK = 0xFFFFFFFF
VMAC = "02:00:00:00:00:fe"      # MAC the ARP proxy gives every vIP
PRIO_MISS, PRIO_PUNT, PRIO_RULE = 0, 5, 100


class OFRHMv2Controller(AppBase):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        t_init = time.time()
        self.cfg = load_config()
        self.cookie = COOKIE_BASE | self.cfg.replica_index
        self.datapaths = {}
        self.pool_net = ipaddress.ip_network(self.cfg.pool_cidr)
        self._state_lock = threading.Lock()
        self._barriers = {}              # (dpid, xid) -> (sent perf_counter, mutation seq)
        self._held = {}                  # (dpid, xid) -> (held since, PacketOut) awaiting its barrier
        self.stack = Stack(self.cfg, on_mutation=self._on_mutation, on_withdraw=self._on_withdraw)
        self.meter = self.stack.meter
        self.by_id = {h.host_id: h for h in self.stack.hosts}
        self.stack.start()
        self._write_state()
        self.meter.emit("ready", t_init=t_init, startup_s=time.time() - t_init,
                        placed=sum(1 for h in self.stack.hosts if h.current_vip),
                        counters=dict(self.meter.counters))
        threading.Thread(target=self._state_loop, daemon=True).start()
        logger.info(f"v2 replica {self.cfg.replica_index}: {len(self.stack.hosts)} hosts, "
                    f"pool {self.cfg.pool_cidr} (n={len(self.stack.pool.available_vips)}), "
                    f"entropy {self.cfg.entropy_source}, coordination "
                    f"{self.cfg.coordination_mode if self.cfg.coordination_scope else 'none'}"
                    f"/{self.cfg.lane_assignment}, I={self.cfg.mutation_interval}s")

    # -- state file (read by controller/dns_server.py) ----------------------

    def _write_state(self):
        with self._state_lock:
            write_state(self.stack, self.cfg.state_file)

    def _state_loop(self):
        while True:
            time.sleep(0.25)
            try:
                self._write_state()
            except Exception as e:
                logger.error(f"State write error: {e}")

    # -- OpenFlow helpers ----------------------------------------------------

    def _send(self, dp, msg):
        self.meter.inc(f"of_tx:{type(msg).__name__}")
        dp.send_msg(msg)

    def _flow(self, dp, priority, match, actions, hard_timeout=0, idle_timeout=0, cookie=None):
        p, o = dp.ofproto_parser, dp.ofproto
        inst = [p.OFPInstructionActions(o.OFPIT_APPLY_ACTIONS, actions)]
        self._send(dp, p.OFPFlowMod(datapath=dp, priority=priority, match=match, instructions=inst,
                                    cookie=self.cookie if cookie is None else cookie,
                                    hard_timeout=hard_timeout, idle_timeout=idle_timeout))

    def _delete(self, dp, match):
        p, o = dp.ofproto_parser, dp.ofproto
        self._send(dp, p.OFPFlowMod(datapath=dp, command=o.OFPFC_DELETE, cookie=self.cookie,
                                    cookie_mask=COOKIE_MASK, out_port=o.OFPP_ANY,
                                    out_group=o.OFPG_ANY, match=match))

    # -- switch connection ---------------------------------------------------

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features_handler(self, ev):
        dp = ev.msg.datapath
        p, o = dp.ofproto_parser, dp.ofproto
        self.datapaths[dp.id] = dp
        net = (str(self.pool_net.network_address), str(self.pool_net.netmask))
        # Shared rules: same cookie (0) from every replica, so they never fight.
        self._flow(dp, PRIO_MISS, p.OFPMatch(), [p.OFPActionOutput(o.OFPP_NORMAL)], cookie=0)
        to_ctl = [p.OFPActionOutput(o.OFPP_CONTROLLER, o.OFPCML_NO_BUFFER)]
        self._flow(dp, PRIO_PUNT, p.OFPMatch(eth_type=0x0806, arp_tpa=net), to_ctl, cookie=0)
        self._flow(dp, PRIO_PUNT, p.OFPMatch(eth_type=0x0800, ipv4_dst=net), to_ctl, cookie=0)
        # The connect time as the controller sees it: OVSDB's is_connected lags
        # the real connection by several seconds (E16 cold start).
        self.meter.emit("switch", dpid=dp.id)
        logger.info(f"Switch {dp.id} connected")

    # -- packet-in -----------------------------------------------------------

    def _holder(self, vip):
        host_id = self.stack.pool.in_use_map.get(vip)
        return self.by_id.get(host_id) if host_id else None

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in_handler(self, ev):
        msg = ev.msg
        dp = msg.datapath
        self.meter.inc("of_rx:PacketIn")
        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocol(ethernet.ethernet)
        if eth is None or eth.ethertype == ether_types.ETH_TYPE_LLDP:
            return
        a = pkt.get_protocol(arp.arp)
        if a is not None:
            if a.opcode == arp.ARP_REQUEST and self._holder(a.dst_ip):
                self._arp_reply(dp, msg.match["in_port"], a)
            return
        ip = pkt.get_protocol(ipv4.ipv4)
        if ip is not None:
            host = self._holder(ip.dst)
            if host is not None:
                self._install(dp, msg, ip, host)

    def _arp_reply(self, dp, in_port, req):
        p, o = dp.ofproto_parser, dp.ofproto
        out = packet.Packet()
        out.add_protocol(ethernet.ethernet(dst=req.src_mac, src=VMAC, ethertype=ether_types.ETH_TYPE_ARP))
        out.add_protocol(arp.arp(opcode=arp.ARP_REPLY, src_mac=VMAC, src_ip=req.dst_ip,
                                 dst_mac=req.src_mac, dst_ip=req.src_ip))
        out.serialize()
        self._send(dp, p.OFPPacketOut(datapath=dp, buffer_id=o.OFP_NO_BUFFER, in_port=o.OFPP_CONTROLLER,
                                      actions=[p.OFPActionOutput(in_port)], data=out.data))

    def _install(self, dp, msg, ip, host):
        """Case 1: rewrite vIP -> rIP inbound and rIP -> vIP back to this client."""
        p, o = dp.ofproto_parser, dp.ofproto
        vip, rip, client = ip.dst, host.real_ip, ip.src
        hard = max(int(self.cfg.mutation_interval) + 2, 5)
        act_in = [p.OFPActionSetField(eth_dst=host_mac(rip)), p.OFPActionSetField(ipv4_dst=rip),
                  p.OFPActionOutput(o.OFPP_NORMAL)]
        self._flow(dp, PRIO_RULE, p.OFPMatch(eth_type=0x0800, ipv4_dst=vip), act_in, hard_timeout=hard)
        act_out = [p.OFPActionSetField(ipv4_src=vip), p.OFPActionOutput(o.OFPP_NORMAL)]
        self._flow(dp, PRIO_RULE, p.OFPMatch(eth_type=0x0800, ipv4_src=rip, ipv4_dst=client), act_out,
                   hard_timeout=hard)
        data = msg.data if msg.buffer_id == o.OFP_NO_BUFFER else None
        out = p.OFPPacketOut(datapath=dp, buffer_id=msg.buffer_id, in_port=msg.match["in_port"],
                             actions=act_in, data=data)
        # Release the packet only once the switch has applied both rules, plus
        # install_settle_s for OVS to revalidate its kernel megaflows (a barrier
        # does not wait for that). Sent at once, the backend's SYN-ACK came back
        # through a stale megaflow without the rIP -> vIP rewrite, the client
        # reset it, and every first request to a new vIP waited out a 1 s SYN
        # retransmission. Disabling megaflows removed the delay, confirming the cause.
        barrier = p.OFPBarrierRequest(dp)
        dp.set_xid(barrier)
        now = time.monotonic()
        for key in [k for k, (t, _) in self._held.items() if now - t > 5.0]:
            del self._held[key]          # barrier never answered (switch gone)
        self._held[(dp.id, barrier.xid)] = (now, out)
        self._send(dp, barrier)
        self.meter.inc("flow_install")

    # -- mutation and withdrawal ----------------------------------------------

    def _remove(self, host, vip, rec=None):
        """Delete this replica's rules for (vip, host) on every switch, then barrier."""
        t0 = time.perf_counter()
        for dp in list(self.datapaths.values()):
            p = dp.ofproto_parser
            try:
                self._delete(dp, p.OFPMatch(eth_type=0x0800, ipv4_dst=vip))
                self._delete(dp, p.OFPMatch(eth_type=0x0800, ipv4_src=host.real_ip))
                barrier = p.OFPBarrierRequest(dp)
                dp.set_xid(barrier)
                self._barriers[(dp.id, barrier.xid)] = (time.perf_counter(),
                                                        rec.get("seq") if rec else None)
                self._send(dp, barrier)
            except Exception as e:
                logger.error(f"Flow delete error on switch {dp.id}: {e}")
        if rec is not None:
            rec["flowmod_send_s"] = time.perf_counter() - t0

    def _on_mutation(self, host, old, new, rec):
        if old:
            self._remove(host, old, rec)
        t0 = time.perf_counter()
        self._write_state()
        rec["state_write_s"] = time.perf_counter() - t0

    def _on_withdraw(self, host, old):
        self._remove(host, old)
        self.meter.inc("withdraw")
        self.meter.emit("withdraw", host=host.host_id, vip=old)
        self._write_state()

    @set_ev_cls(ofp_event.EventOFPBarrierReply, MAIN_DISPATCHER)
    def barrier_reply_handler(self, ev):
        dp = ev.msg.datapath
        held = self._held.pop((dp.id, ev.msg.xid), None)
        if held is not None:
            if self.cfg.install_settle_s > 0:
                # A green thread under the os-ken hub (threading is patched).
                threading.Timer(self.cfg.install_settle_s, self._send, (dp, held[1])).start()
            else:
                self._send(dp, held[1])
        sent = self._barriers.pop((dp.id, ev.msg.xid), None)
        if sent is not None:
            self.meter.emit("barrier", dpid=dp.id, seq=sent[1], rtt_s=time.perf_counter() - sent[0])
