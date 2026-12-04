"""Chaos test: remote unreachable then back (clear error, no corruption)."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent_ledger.backend import GitBackend
from agent_ledger.core import Ledger
from agent_ledger.errors import BackendError, LedgerBusyError
from tests.harness import SimCluster, onboard


def test_remote_unreachable_then_back(tmp_path: Path) -> None:
    cluster = SimCluster.create(tmp_path, n=2)
    onboard(cluster)

    alice_clone = cluster.clones["alice"]
    alice_be = GitBackend(alice_clone.repo_dir, base_delay=0.01, max_delay=0.02, max_tries=2)
    alice = Ledger(alice_be, "alice")
    alice.create_task("T-1", "Before outage")
    alice.claim("T-1")

    offline_remote = tmp_path / "remote.git.offline"
    cluster.bare_remote.rename(offline_remote)

    # Doctor reports remote reachable failure clearly
    doc_proc = alice_clone.run_cli("doctor", check=False)
    assert doc_proc.returncode != 0
    assert "cannot reach remote" in doc_proc.stdout or "cannot reach remote" in doc_proc.stderr

    # Backend remote_has_branch raises BackendError; transact fails cleanly with LedgerBusyError
    with pytest.raises(BackendError, match="cannot reach remote"):
        alice_be.remote_has_branch()

    with pytest.raises(LedgerBusyError):
        alice.create_task("T-2", "During outage")

    alice_clone.assert_main_untouched()

    # Bring remote back online
    offline_remote.rename(cluster.bare_remote)

    doc_after = alice_clone.run_cli("doctor")
    assert all(c["status"] != "fail" for c in doc_after["checks"])

    created = alice.create_task("T-2", "After recovery")
    assert created["id"] == "T-2"
    board = alice.board()
    assert {t["id"] for t in board["tasks"]} == {"T-1", "T-2"}
