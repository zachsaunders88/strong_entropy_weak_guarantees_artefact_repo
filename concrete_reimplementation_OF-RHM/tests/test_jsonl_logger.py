"""Tests for the thread-safe JSONL logger helper."""

import json
import os
import sys
import tempfile
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shared.experiment_utils import open_jsonl_logger


def test_jsonl_logger_writes_one_record_per_line():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "log.jsonl")
        write = open_jsonl_logger(path)
        write({"a": 1})
        write({"b": "two", "n": [1, 2, 3]})
        write.close()
        with open(path) as f:
            lines = f.readlines()
        assert len(lines) == 2
        assert json.loads(lines[0]) == {"a": 1}
        assert json.loads(lines[1]) == {"b": "two", "n": [1, 2, 3]}


def test_jsonl_logger_is_thread_safe():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "log.jsonl")
        write = open_jsonl_logger(path)

        def worker(i):
            for j in range(100):
                write({"thread": i, "j": j})

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        write.close()

        with open(path) as f:
            lines = f.readlines()
        assert len(lines) == 800
        # Every line is valid JSON (no interleaving)
        for line in lines:
            json.loads(line)


def test_jsonl_logger_context_manager_closes_on_exit():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "log.jsonl")
        with open_jsonl_logger(path) as write:
            write({"ok": 1})
        # After context exit, further writes must fail.
        with pytest.raises(ValueError, match="write after close"):
            write({"too": "late"})
        with open(path) as f:
            lines = f.readlines()
        assert len(lines) == 1
        assert json.loads(lines[0]) == {"ok": 1}
