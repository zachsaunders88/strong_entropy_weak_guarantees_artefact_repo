#!/usr/bin/env python3
"""
Long-lived flow client for E17 (stdlib; runs in the client namespace).

Per host: resolve, open TCP to <vip>:9000, send 1 KB every --period seconds
and wait for its echo (--timeout). A missing echo or a socket error is a
disruption: the client records it, re-resolves and reconnects, and records
how long until the next echo succeeded. This is what an established session
sees when its host mutates (FB-O8).

  python3 experiments/cost_longflow.py --hosts host-1,host-2 --duration 600 --out flows.jsonl
"""

import argparse
import json
import socket
import threading
import time
import urllib.request

CHUNK = b"x" * 1024


def resolve(dns, name, timeout):
    with urllib.request.urlopen(f"{dns}/dns_resolve?name={name}", timeout=timeout) as resp:
        return json.load(resp)["vip"]


def flow(name, args, out, lock, stop):
    def log(**kw):
        with lock:
            out.write(json.dumps(dict(ts=time.time(), host=name, **kw)) + "\n")

    sock, vip, down_since = None, None, None
    while not stop.is_set():
        try:
            if sock is None:
                vip = resolve(args.dns, name, args.timeout)
                sock = socket.create_connection((vip, 9000), timeout=args.timeout)
                sock.settimeout(args.timeout)
                log(event="connect", vip=vip)
            sock.sendall(CHUNK)
            got = 0
            while got < len(CHUNK):
                part = sock.recv(len(CHUNK) - got)
                if not part:
                    raise ConnectionError("closed")
                got += len(part)
            if down_since is not None:
                log(event="recovered", vip=vip, outage_s=time.time() - down_since)
                down_since = None
        except Exception as e:
            if down_since is None:
                down_since = time.time()
                log(event="disrupted", vip=vip, err=type(e).__name__)
            try:
                if sock:
                    sock.close()
            except Exception:
                pass
            sock = None
            stop.wait(0.1)
            continue
        stop.wait(args.period)
    if down_since is not None:
        log(event="end_down", vip=vip, outage_s=time.time() - down_since)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--dns", default="http://192.168.1.1:8080")
    p.add_argument("--hosts", required=True)
    p.add_argument("--duration", type=float, default=600)
    p.add_argument("--period", type=float, default=0.1)
    p.add_argument("--timeout", type=float, default=1.0)
    p.add_argument("--out", required=True)
    args = p.parse_args()
    stop, lock = threading.Event(), threading.Lock()
    with open(args.out, "a", buffering=1) as out:
        ts = [threading.Thread(target=flow, args=(h, args, out, lock, stop), daemon=True)
              for h in args.hosts.split(",")]
        for t in ts:
            t.start()
        time.sleep(args.duration)
        stop.set()
        for t in ts:
            t.join(timeout=args.timeout + 2)


if __name__ == "__main__":
    main()
