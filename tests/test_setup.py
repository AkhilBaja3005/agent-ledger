"""Setup and doctor tests (DESIGN.md sections 3, 5, 10)."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from tests.harness import SimCluster


@pytest.mark.cli
def test_init_creates_orphan_ledger_and_leaves_main_untouched(
    sim_cluster_6: SimCluster,
    require_cli: str,
) -> None:
    lead = sim_cluster_6.lead
    res = lead.run_cli("init", "--handle", lead.handle)
    assert isinstance(res, dict)
    assert res.get("branch") == sim_cluster_6.ledger_branch

    # Worktree lives inside .git/agent-ledger-wt, leaving working tree clean
    wt = lead.worktree_path()
    assert wt.is_dir()
    assert (wt / "ledger.json").is_file()
    assert (wt / "members" / f"{lead.handle}.json").is_file()

    ledger = json.loads((wt / "ledger.json").read_text(encoding="utf-8"))
    assert ledger["settings"]["lead"] == lead.handle

    sim_cluster_6.assert_orphan_ledger_branch()
    sim_cluster_6.assert_all_main_untouched()


@pytest.mark.cli
def test_doctor_reports_identity_worktree_and_clock_skew(
    sim_cluster_6: SimCluster,
    require_cli: str,
) -> None:
    lead = sim_cluster_6.lead
    lead.run_cli("init", "--handle", lead.handle)

    doc = lead.run_cli("doctor")
    assert isinstance(doc, dict)
    assert doc.get("ok") is True
    assert doc.get("handle") == lead.handle

    # Verify clock skew warning when commit timestamp is >60s ahead
    wt = lead.worktree_path()
    future = (datetime.now(timezone.utc) + timedelta(seconds=120)).strftime("%Y-%m-%dT%H:%M:%SZ")
    env = os.environ.copy()
    env["GIT_AUTHOR_DATE"] = future
    env["GIT_COMMITTER_DATE"] = future
    subprocess.run(
        ["git", "commit", "--allow-empty", "-qm", "skew probe"],
        cwd=wt,
        env=env,
        check=True,
    )
    subprocess.run(["git", "push", "-q", "origin", sim_cluster_6.ledger_branch], cwd=wt, check=True)

    skew_doc = lead.run_cli("doctor", check=False)
    if isinstance(skew_doc, dict):
        warnings = json.dumps(skew_doc.get("warnings", [])).lower()
        assert "skew" in warnings or "clock" in warnings
