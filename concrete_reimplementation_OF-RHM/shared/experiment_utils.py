"""Shared utilities for experiment scripts."""

import math
import platform
import sys


def get_reproducibility_metadata():
    """Return environment metadata for inclusion in results JSON."""
    meta = {
        'python_version': sys.version,
        'platform': platform.platform(),
        'machine': platform.machine(),
    }
    try:
        import scipy
        meta['scipy_version'] = scipy.__version__
    except ImportError:
        meta['scipy_version'] = None
    return meta


def wilson_ci(p, n, z=1.96):
    """Wilson score confidence interval for proportion p with n observations."""
    if n == 0:
        return 0.0, 0.0
    denom = 1 + z ** 2 / n
    centre = p + z ** 2 / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z ** 2 / (4 * n ** 2))
    ci_low = (centre - margin) / denom
    ci_high = (centre + margin) / denom
    return ci_low, ci_high


def birthday_bound(k, n):
    """Theoretical Birthday Paradox collision probability for k draws from n items."""
    if k > n:
        return 1.0
    p_no_collision = 1.0
    for i in range(k):
        p_no_collision *= (n - i) / n
    return 1.0 - p_no_collision


class _JsonlWriter:
    """Thread-safe append-one-record-per-line JSONL writer.

    Exposed via `open_jsonl_logger(path)` so callers see a function-like
    object (`write({...})`) but can also call `write.close()` when done.
    Also supports the context-manager protocol.
    """

    def __init__(self, path):
        import threading
        self._lock = threading.Lock()
        self._fp = open(path, "a", buffering=1)
        self._closed = False

    def __call__(self, record):
        import json
        line = json.dumps(record, separators=(",", ":"))
        with self._lock:
            if self._closed:
                raise ValueError("write after close")
            self._fp.write(line + "\n")
            self._fp.flush()

    def close(self):
        with self._lock:
            if not self._closed:
                self._fp.close()
                self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def open_jsonl_logger(path):
    """
    Open a JSONL log file at `path` and return a thread-safe writer that
    appends one JSON object per line. The returned object is callable —
    `write({...})` — and also exposes a `.close()` method and the context
    manager protocol.

    Args:
        path: filesystem path to write to (parent directory must exist).

    Returns:
        A `_JsonlWriter` instance; callers can treat it as a callable.
    """
    return _JsonlWriter(path)


def get_hardware_metadata():
    """CPU, memory, virtualisation and switch/controller versions (NET-0)."""
    import os
    import subprocess

    def run(cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            return None

    def read(path):
        try:
            with open(path) as f:
                return f.read().strip()
        except OSError:
            return None

    cpuinfo = read('/proc/cpuinfo') or ''
    model = next((l.split(':', 1)[1].strip() for l in cpuinfo.splitlines()
                  if l.startswith('model name')), platform.processor())
    meminfo = read('/proc/meminfo') or ''
    mem_kb = next((int(l.split()[1]) for l in meminfo.splitlines() if l.startswith('MemTotal')), None)
    try:
        from importlib.metadata import version
        osken = version('os-ken')
    except Exception:
        osken = None
    return {
        'cpu_model': model,
        'logical_cpus': os.cpu_count(),
        'governor': read('/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor'),
        'mem_gb': round(mem_kb / 2**20, 1) if mem_kb else None,
        'kernel': platform.release(),
        'virtualisation': run(['systemd-detect-virt']),
        'ovs_version': (run(['ovs-vsctl', '--version']) or '').splitlines()[0:1],
        'os_ken_version': osken,
    }
