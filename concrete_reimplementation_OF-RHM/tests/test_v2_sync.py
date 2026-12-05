"""shared/v2/ must match the logical reimplementation (tools/sync_v2.py)."""

import hashlib
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "tools"))

import sync_v2  # noqa: E402


def test_vendored_files_match_their_recorded_hashes():
    with open(os.path.join(sync_v2.DEST, "SOURCE")) as f:
        source = json.load(f)
    assert set(source["files"]) == set(sync_v2.FILES.values())
    for dst, digest in source["files"].items():
        with open(os.path.join(sync_v2.DEST, dst)) as f:
            assert hashlib.sha256(f.read().encode()).hexdigest() == digest, f"{dst} edited by hand"


@pytest.mark.skipif(not os.path.isdir(sync_v2.LOGICAL), reason="logical tree not present")
def test_vendored_copy_matches_the_logical_source():
    stale = sync_v2.stale(sync_v2.render())
    assert not stale, f"run tools/sync_v2.py: {stale}"
