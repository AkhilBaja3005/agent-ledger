"""Shared pytest fixtures for agent-ledger QA."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from tests.harness import SimCluster


def _try_import_core() -> dict[str, Any] | None:
    """Attempt to import core agent-ledger modules when merged into main."""
    for mod_name in ("agent_ledger.core", "agent_ledger.backend", "agent_ledger.backends"):
        try:
            mod = __import__(mod_name, fromlist=["LedgerBackend"])
            if hasattr(mod, "LedgerBackend") or hasattr(mod, "GitBackend"):
                return {"module": mod}
        except ImportError:
            continue
    return None


@pytest.fixture(params=[2, 6, 10], ids=["N=2", "N=6", "N=10"])
def sim_cluster(request: pytest.FixtureRequest, tmp_path: Path) -> SimCluster:
    """Parameterised N=2/6/10 simulation cluster with bare remote + N clones."""
    return SimCluster.create(tmp_path, n=request.param)


@pytest.fixture
def sim_cluster_6(tmp_path: Path) -> SimCluster:
    """Six-person simulation cluster: alice (lead), bob, chen, dana, eli, fatima."""
    return SimCluster.create(tmp_path, n=6)


@pytest.fixture
def require_core() -> dict[str, Any]:
    """Skip tests cleanly until core LedgerBackend & negotiation land on main."""
    core = _try_import_core()
    if core is None:
        pytest.skip("Waiting for core package (DESIGN.md sections 3-7) to merge into main")
    return core


@pytest.fixture
def require_cli() -> str:
    """Skip tests cleanly until agent-ledger CLI lands on main."""
    exe = shutil.which("agent-ledger")
    if exe is None:
        pytest.skip("Waiting for agent-ledger CLI (DESIGN.md sections 3-9) to merge into main")
    return exe


@pytest.fixture(params=["memory", "git"], ids=["MemoryBackend", "GitBackend"])
def backend_kind(request: pytest.FixtureRequest, require_core: dict[str, Any]) -> str:
    """Parameterise negotiation/core tests over both MemoryBackend and GitBackend."""
    return str(request.param)


# core-level cluster fixture (MemoryBackend / GitBackend), used by tests/test_core.py
from tests.core_cluster import make  # noqa: E402,F401
