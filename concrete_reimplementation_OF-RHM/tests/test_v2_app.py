"""
controller/ofrhm_v2_app.py against a fake datapath: the rules it installs on
connect, the ARP proxy and Case 1 rules only for vIPs it holds, and the
cookie-scoped delete plus barrier on mutation.
"""

import time
from types import SimpleNamespace

import pytest

pytest.importorskip("os_ken")

from os_ken.lib.packet import arp, ethernet, ipv4, packet  # noqa: E402
from os_ken.ofproto import ofproto_v1_3, ofproto_v1_3_parser  # noqa: E402


class FakeDatapath:
    def __init__(self, dpid=1):
        self.id = dpid
        self.ofproto = ofproto_v1_3
        self.ofproto_parser = ofproto_v1_3_parser
        self.sent = []
        self._xid = 0

    def send_msg(self, msg):
        self.sent.append(msg)

    def set_xid(self, msg):
        self._xid += 1
        msg.xid = self._xid


def _app(monkeypatch, tmp_path, **env):
    base = dict(OFRHM_REPLICA_INDEX="1", OFRHM_HOSTS_COUNT="2", OFRHM_POOL_CIDR="10.0.1.0/28",
                OFRHM_ENTROPY_PROVIDER="csprng", OFRHM_MUTATION_INTERVAL="0.3",
                OFRHM_MUTATION_JITTER="0.05", OFRHM_REUSE_TIMEOUT="0",
                OFRHM_STATE_FILE=str(tmp_path / "state.json"),
                OFRHM_COSTMETER=str(tmp_path / "cost.jsonl"), OFRHM_COSTMETER_EVERY="0")
    base.update(env)
    for k, v in base.items():
        monkeypatch.setenv(k, v)
    from controller.ofrhm_v2_app import OFRHMv2Controller
    return OFRHMv2Controller()


def _pkt_in(dp, data, in_port=1):
    msg = ofproto_v1_3_parser.OFPPacketIn(dp, buffer_id=ofproto_v1_3.OFP_NO_BUFFER,
                                          match=ofproto_v1_3_parser.OFPMatch(in_port=in_port),
                                          data=data)
    msg.datapath = dp
    return SimpleNamespace(msg=msg)


def _arp_req(target):
    p = packet.Packet()
    p.add_protocol(ethernet.ethernet(dst="ff:ff:ff:ff:ff:ff", src="02:00:00:00:00:01", ethertype=0x0806))
    p.add_protocol(arp.arp(opcode=arp.ARP_REQUEST, src_mac="02:00:00:00:00:01", src_ip="10.0.0.254",
                           dst_mac="00:00:00:00:00:00", dst_ip=target))
    p.serialize()
    return p.data


def _ip_to(dst, src="192.168.1.10"):
    p = packet.Packet()
    p.add_protocol(ethernet.ethernet(dst="02:00:00:00:00:fe", src="02:00:00:00:00:01", ethertype=0x0800))
    p.add_protocol(ipv4.ipv4(src=src, dst=dst, proto=17))
    p.serialize()
    return p.data


def test_v2_app_rules_ownership_and_mutation(monkeypatch, tmp_path):
    app = _app(monkeypatch, tmp_path)
    try:
        app.stack.scheduler.running = False          # drive mutations by hand below
        time.sleep(0.4)
        dp = FakeDatapath()
        app.switch_features_handler(SimpleNamespace(msg=SimpleNamespace(datapath=dp)))
        mods = [m for m in dp.sent if isinstance(m, ofproto_v1_3_parser.OFPFlowMod)]
        assert sorted(m.priority for m in mods) == [0, 5, 5] and all(m.cookie == 0 for m in mods)

        # Hosts h3, h4 (offset 2) belong to replica 1.
        assert {h.host_id for h in app.stack.hosts} == {"h3", "h4"}
        mine = app.stack.hosts[0].current_vip
        other = next(v for v in app.stack.pool.available_vips if v not in app.stack.pool.in_use_map)

        dp.sent.clear()
        app.packet_in_handler(_pkt_in(dp, _arp_req(other)))
        assert dp.sent == []                          # not ours: another replica answers
        app.packet_in_handler(_pkt_in(dp, _arp_req(mine)))
        assert len(dp.sent) == 1 and isinstance(dp.sent[0], ofproto_v1_3_parser.OFPPacketOut)

        dp.sent.clear()
        app.packet_in_handler(_pkt_in(dp, _ip_to(mine)))
        rules = [m for m in dp.sent if isinstance(m, ofproto_v1_3_parser.OFPFlowMod)]
        assert len(rules) == 2 and all(m.cookie == app.cookie and m.priority == 100 for m in rules)
        assert any(dict(m.match.items()).get("ipv4_dst") == mine for m in rules)
        # The packet waits for the barrier, so the return rewrite is in place
        # before the backend can answer.
        assert isinstance(dp.sent[-1], ofproto_v1_3_parser.OFPBarrierRequest)
        assert not any(isinstance(m, ofproto_v1_3_parser.OFPPacketOut) for m in dp.sent)
        dp.sent.clear()
        app.barrier_reply_handler(SimpleNamespace(msg=SimpleNamespace(datapath=dp, xid=dp._xid)))
        assert dp.sent == []                          # still settling (default 10 ms)
        time.sleep(0.1)
        assert len(dp.sent) == 1 and isinstance(dp.sent[0], ofproto_v1_3_parser.OFPPacketOut)
        app.barrier_reply_handler(SimpleNamespace(msg=SimpleNamespace(datapath=dp, xid=dp._xid)))
        time.sleep(0.1)
        assert len(dp.sent) == 1                      # released once only

        dp.sent.clear()
        host = app.stack.hosts[0]
        app.stack.scheduler.mutate_host_at(host)
        assert host.current_vip != mine
        deletes = [m for m in dp.sent if isinstance(m, ofproto_v1_3_parser.OFPFlowMod)]
        assert len(deletes) == 2 and all(m.command == ofproto_v1_3.OFPFC_DELETE
                                         and m.cookie == app.cookie and m.cookie_mask for m in deletes)
        barrier = [m for m in dp.sent if isinstance(m, ofproto_v1_3_parser.OFPBarrierRequest)]
        assert len(barrier) == 1
        reply = SimpleNamespace(msg=SimpleNamespace(datapath=dp, xid=barrier[0].xid))
        app.barrier_reply_handler(reply)
        import json
        recs = [json.loads(l) for l in open(tmp_path / "cost.jsonl")]
        assert any(r["type"] == "barrier" for r in recs)
        assert any(r["type"] == "switch" and r["dpid"] == dp.id for r in recs)
        mut = [r for r in recs if r["type"] == "mutation" and r["ok"]][-1]
        assert {"flowmod_send_s", "state_write_s", "network_s", "local_s"} <= set(mut)
        state = json.load(open(tmp_path / "state.json"))
        assert state["hosts"]["host-3"]["current_vip"] == host.current_vip
    finally:
        app.stack.scheduler.running = False
