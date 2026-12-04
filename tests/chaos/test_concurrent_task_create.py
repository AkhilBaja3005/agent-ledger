"""Chaos test: same task id created by two members at once."""
from __future__ import annotations

import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent_ledger import CloneBackend, Ledger


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def test_same_task_id_created_by_two_members_simultaneously(tmp_path: Path) -> None:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "agent-ledger", str(bare))

    alice_be = CloneBackend.open(str(bare), str(tmp_path / "alice"), base_delay=0.02, max_delay=0.1, seed=1)
    bob_be = CloneBackend.open(str(bare), str(tmp_path / "bob"), base_delay=0.02, max_delay=0.1, seed=2)
    for h in ("alice", "bob"):
        _git(tmp_path / h, "config", "user.email", f"{h}@example.com")
        _git(tmp_path / h, "config", "user.name", h)

    alice = Ledger(alice_be, "alice")
    bob = Ledger(bob_be, "bob")
    alice.add_member(email="alice@example.com", role="lead")
    bob.add_member(email="bob@example.com", role="member")

    barrier = threading.Barrier(2)

    def create(ledger: Ledger):
        barrier.wait(timeout=5)
        return ledger.create_task("T-same", "Concurrent task")

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(create, alice)
        f2 = pool.submit(create, bob)
        r1 = f1.result(timeout=15)
        r2 = f2.result(timeout=15)

    assert r1["id"] == "T-same"
    assert r2["id"] == "T-same"
    assert r1["created_by"] == r2["created_by"]

    board = alice.board()
    same_tasks = [t for t in board["tasks"] if t["id"] == "T-same"]
    assert len(same_tasks) == 1

    created_events = [e for e in alice.events() if e["kind"] == "task_created" and e["subject"] == "T-same"]
    assert len(created_events) == 1

    fsck = _git(bare, "fsck", "--full")
    assert fsck.returncode == 0
