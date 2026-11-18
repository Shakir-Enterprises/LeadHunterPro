"""Admission probes process liveness without sending signals on Windows."""
import os
import subprocess
import sys
import time
import pytest
from app.ai import coordinator as module


def test_own_process_never_receives_a_liveness_signal(monkeypatch, tmp_path):
    def refuse_signal(*args):
        raise AssertionError("Admission must not send a signal to its own process")
    monkeypatch.setattr(module.os, "kill", refuse_signal)
    with module.AICoordinator(tmp_path / "queue.db", wait_seconds=1).slot("fixture-resource"):
        assert module._process_alive(os.getpid())


def test_process_liveness_tracks_real_child_exit():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert module._process_alive(child.pid)
    finally:
        child.terminate()
        child.wait(timeout=5)
    assert module._process_alive(child.pid) is False


def test_dead_process_lease_does_not_block_next_request(tmp_path, monkeypatch):
    queue = module.AICoordinator(tmp_path / "queue.db", wait_seconds=1)
    with queue._conn() as conn:
        conn.execute("INSERT INTO ai_requests VALUES(?,?,?,?,?,?,?,?)",
                     ("stale", "fixture-resource", "other", "research", time.time(),
                      time.time() + 300, 99999999, "active"))
    original = module._process_alive
    monkeypatch.setattr(module, "_process_alive", lambda pid: False if pid == 99999999 else original(pid))
    with queue.slot("fixture-resource"):
        with queue._conn() as conn:
            assert conn.execute("SELECT COUNT(*) FROM ai_requests WHERE id='stale'").fetchone()[0] == 0
