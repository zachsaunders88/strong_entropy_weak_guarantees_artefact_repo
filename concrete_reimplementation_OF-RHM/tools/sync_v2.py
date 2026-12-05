#!/usr/bin/env python3
"""
Vendor the DEAD v2.0 code from the logical reimplementation into shared/v2/.

Files are copied unchanged except for import prefixes (controller.* and
common.* become shared.v2.*). shared/v2/SOURCE records the logical commit and
a SHA-256 of each vendored file; tests/test_v2_sync.py fails when the copy no
longer matches what this script would produce, which is how the concrete tree
ended up on v1.1 last time.

  python3 tools/sync_v2.py           # write shared/v2/
  python3 tools/sync_v2.py --check   # exit 1 if shared/v2/ is stale
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGICAL = os.path.join(os.path.dirname(HERE), "logical_reimplementation_OF-RHM")
DEST = os.path.join(HERE, "shared", "v2")

# logical path -> path under shared/v2/
FILES = {
    "controller/vip_allocator.py": "vip_allocator.py",
    "controller/lanes.py": "lanes.py",
    "controller/health.py": "health.py",
    "controller/membership.py": "membership.py",
    "controller/mutation.py": "mutation.py",
    "controller/wiring.py": "wiring.py",
    "common/config.py": "config.py",
    "common/logger.py": "logger.py",
    "controller/dead/__init__.py": "dead/__init__.py",
    "controller/dead/emn.py": "dead/emn.py",
    "controller/dead/epoch.py": "dead/epoch.py",
    "controller/dead/leases.py": "dead/leases.py",
    "controller/dead/reseeder.py": "dead/reseeder.py",
    "controller/dead/server.py": "dead/server.py",
    "controller/dead/dead_server.py": "dead/dead_server.py",
}

IMPORT = re.compile(r"^(\s*)(from|import) (controller\.dead|controller|common)\.", re.M)


def rewrite(text: str) -> str:
    def sub(m):
        target = "shared.v2.dead" if m.group(3) == "controller.dead" else "shared.v2"
        return f"{m.group(1)}{m.group(2)} {target}."
    return IMPORT.sub(sub, text)


def render() -> dict:
    """Vendored path -> content, as this script would write it."""
    out = {}
    for src, dst in FILES.items():
        with open(os.path.join(LOGICAL, src)) as f:
            out[dst] = rewrite(f.read())
    return out


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def logical_commit() -> str:
    try:
        return subprocess.check_output(["git", "-C", LOGICAL, "log", "-1", "--format=%H", "--", "."],
                                       text=True).strip()
    except Exception:
        return "unknown"


def stale(rendered: dict) -> list:
    bad = []
    for dst, text in rendered.items():
        path = os.path.join(DEST, dst)
        if not os.path.exists(path):
            bad.append(f"missing {dst}")
            continue
        with open(path) as f:
            if f.read() != text:
                bad.append(f"differs {dst}")
    return bad


def write(rendered: dict):
    os.makedirs(os.path.join(DEST, "dead"), exist_ok=True)
    with open(os.path.join(DEST, "__init__.py"), "w") as f:
        f.write('"""DEAD v2.0, vendored from the logical reimplementation by tools/sync_v2.py. Do not edit."""\n')
    for dst, text in rendered.items():
        with open(os.path.join(DEST, dst), "w") as f:
            f.write(text)
    source = dict(logical_commit=logical_commit(),
                  files={dst: sha(text) for dst, text in sorted(rendered.items())})
    with open(os.path.join(DEST, "SOURCE"), "w") as f:
        json.dump(source, f, indent=2)
        f.write("\n")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    rendered = render()
    if args.check:
        bad = stale(rendered)
        for line in bad:
            print(line)
        return 1 if bad else 0
    write(rendered)
    print(f"wrote {len(rendered)} files to {os.path.relpath(DEST, HERE)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
