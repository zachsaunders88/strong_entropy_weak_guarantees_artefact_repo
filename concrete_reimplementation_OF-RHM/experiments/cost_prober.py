#!/usr/bin/env python3
"""
Client-side prober for the v2 testbed (E13, E14, E17, E19). Stdlib only: it
runs inside the client's Mininet namespace.

For each host, at --rate requests per second: resolve its name at the
gateway DNS (every request with --resolve always, or once per TTL with
--resolve ttl), GET http://<vip>/, and record which backend answered.

  python3 experiments/cost_prober.py --hosts host-1,host-2 --rate 10 \
      --duration 60 --resolve always --out probe.jsonl

Record: ts, host, vip, fresh (resolved for this request), ok, served_by,
latency_ms (the GET only), resolve_ms, err.
"""

import argparse
import json
import socket
import threading
import time
import urllib.request


def get_json(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.load(resp)


def probe_host(name, args, out, lock, stop):
    period = 1.0 / args.rate
    vip, expires = None, 0.0
    nxt = time.time()
    while not stop.is_set():
        now = time.time()
        if now < nxt:
            stop.wait(nxt - now)
            continue
        nxt += period
        rec = dict(ts=time.time(), host=name, fresh=False)
        if args.resolve == "always" or vip is None or time.time() >= expires:
            t0 = time.perf_counter()
            try:
                ans = get_json(f"{args.dns}/dns_resolve?name={name}", args.timeout)
                vip, expires = ans["vip"], time.time() + ans.get("ttl", 0)
                rec["fresh"] = True
            except Exception as e:
                vip = None
                rec.update(ok=False, err=f"resolve:{type(e).__name__}")
            rec["resolve_ms"] = (time.perf_counter() - t0) * 1000
        rec["vip"] = vip
        if vip is not None:
            t0 = time.perf_counter()
            try:
                body = get_json(f"http://{vip}:{args.port}/", args.timeout)
                rec.update(ok=True, served_by=body.get("host_id"))
            except (socket.timeout, TimeoutError):
                rec.update(ok=False, err="timeout")
            except Exception as e:
                rec.update(ok=False, err=type(e).__name__)
            rec["latency_ms"] = (time.perf_counter() - t0) * 1000
        with lock:
            out.write(json.dumps(rec) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--dns", default="http://192.168.1.1:8080")
    p.add_argument("--hosts", required=True, help="comma-separated host names")
    p.add_argument("--rate", type=float, default=1.0, help="requests per second per host")
    p.add_argument("--duration", type=float, default=60)
    p.add_argument("--resolve", choices=["always", "ttl"], default="always")
    p.add_argument("--timeout", type=float, default=1.0)
    p.add_argument("--port", type=int, default=80)
    p.add_argument("--out", required=True)
    args = p.parse_args()
    stop, lock = threading.Event(), threading.Lock()
    with open(args.out, "a", buffering=1) as out:
        threads = [threading.Thread(target=probe_host, args=(h, args, out, lock, stop), daemon=True)
                   for h in args.hosts.split(",")]
        for t in threads:
            t.start()
        time.sleep(args.duration)
        stop.set()
        for t in threads:
            t.join(timeout=args.timeout + 1)


if __name__ == "__main__":
    main()
