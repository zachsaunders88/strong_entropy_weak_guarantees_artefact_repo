"""
Cost instrumentation for the v2.0 controller (E12 to E19).

Off unless OFRHM_COSTMETER names a JSONL file. Records:
  mutation   one per mutation: total, DEAD time and calls inside it, local
             allocation time, flow-mod send time, state write time
  barrier    switch commit time for a mutation's flow deletes (barrier RTT)
  counters   cumulative counters every OFRHM_COSTMETER_EVERY seconds
             (DEAD calls by endpoint, OpenFlow messages by type, packet-ins)

DEAD calls are attributed to the mutation running in the same thread
(thread-local accumulator), so the DEAD time of a mutation includes the
wake/jitter draws only when they happen inside it.
"""

import json
import os
import threading
import time
from collections import Counter
from contextlib import contextmanager


class CostMeter:
    def __init__(self, path: str = "", every_s: float = 10.0, labels: dict = None):
        self.path = path
        self.enabled = bool(path)
        self.labels = labels or {}
        self.counters = Counter()
        self._lock = threading.Lock()
        self._tl = threading.local()
        self._f = open(path, "a", buffering=1) if self.enabled else None
        self._every_s = every_s
        if self.enabled and every_s > 0:
            threading.Thread(target=self._dump_loop, daemon=True).start()

    # -- output ------------------------------------------------------------

    def emit(self, kind: str, **fields):
        if not self.enabled:
            return
        rec = dict(type=kind, ts=time.time(), **self.labels, **fields)
        line = json.dumps(rec)
        with self._lock:
            self._f.write(line + "\n")

    def _dump_loop(self):
        while True:
            time.sleep(self._every_s)
            self.dump_counters()

    def dump_counters(self):
        with self._lock:
            snap = dict(self.counters)
        self.emit("counters", counters=snap)

    # -- counting ----------------------------------------------------------

    def inc(self, name: str, n: int = 1):
        if not self.enabled:
            return
        with self._lock:
            self.counters[name] += n

    def dead_call(self, path: str, elapsed_s: float, ok: bool):
        """Called by the DEAD provider wrapper for every HTTP call."""
        if not self.enabled:
            return
        self.inc(f"dead:{path}")
        if not ok:
            self.inc(f"dead_error:{path}")
        acc = getattr(self._tl, "acc", None)
        if acc is not None:
            acc["dead_s"] += elapsed_s
            acc["dead_calls"] += 1

    # -- mutation spans ----------------------------------------------------

    def begin(self):
        """Start attributing DEAD calls in this thread to one mutation."""
        if self.enabled:
            self._tl.acc = dict(dead_s=0.0, dead_calls=0)

    def end(self) -> dict:
        acc = getattr(self._tl, "acc", None) or dict(dead_s=0.0, dead_calls=0)
        self._tl.acc = None
        return acc

    @contextmanager
    def timed(self, out: dict, key: str):
        t0 = time.perf_counter()
        try:
            yield
        finally:
            out[key] = out.get(key, 0.0) + (time.perf_counter() - t0)


NULL = CostMeter("")


def from_env(labels: dict = None) -> CostMeter:
    path = os.environ.get("OFRHM_COSTMETER", "")
    every = float(os.environ.get("OFRHM_COSTMETER_EVERY", "10"))
    return CostMeter(path, every, labels) if path else NULL
