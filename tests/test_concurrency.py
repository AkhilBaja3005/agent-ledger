"""Concurrency and push-storm tests (DESIGN.md sections 2, 3, 4, 7, 10)."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.harness import SimCluster


@pytest.mark.core
def test_concurrent_same_task_claim_has_single_winner(
    sim_cluster: SimCluster,
    require_core: dict,
) -> None:
    """N=2/6/10 clones race to claim T-same; exactly 1 wins."""
    lead = sim_cluster.lead
    lead.run_cli("init", "--lead", lead.handle)
    lead.run_cli("task", "create", "--id", "T-same", "--title", "Shared target")

    def _claim(member):
        return member.run_cli("task", "claim", "T-same", check=False)

    with ThreadPoolExecutor(max_workers=len(sim_cluster.clones)) as pool:
        results = list(pool.map(_claim, sim_cluster.members))

    winners = [r for r in results if isinstance(r, dict) and r.get("status") == "claimed"]
    assert len(winners) == 1, f"Expected 1 winner among N={len(sim_cluster.clones)}, got {results}"
    sim_cluster.assert_all_main_untouched()


@pytest.mark.core
def test_concurrent_distinct_claims_all_succeed(
    sim_cluster: SimCluster,
    require_core: dict,
) -> None:
    """N=2/6/10 clones concurrently claim T-<handle>; all N succeed."""
    lead = sim_cluster.lead
    lead.run_cli("init", "--lead", lead.handle)
    for m in sim_cluster.members:
        lead.run_cli("task", "create", "--id", f"T-{m.handle}", "--title", f"Task for {m.handle}")

    def _claim(member):
        return member.run_cli("task", "claim", f"T-{member.handle}", check=False)

    with ThreadPoolExecutor(max_workers=len(sim_cluster.clones)) as pool:
        results = list(pool.map(_claim, sim_cluster.members))

    assert all(isinstance(r, dict) and r.get("status") == "claimed" for r in results), results


@pytest.mark.slow
@pytest.mark.core
def test_push_storm_six_agents_fifty_events_each(
    sim_cluster_6: SimCluster,
    require_core: dict,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Six agents write ~50 events each concurrently; assert zero lost events & report retry rate."""
    events_per_agent = 50
    lead = sim_cluster_6.lead
    lead.run_cli("init", "--lead", lead.handle)

    def _storm(member):
        attempts = 0
        failures = 0
        for i in range(events_per_agent):
            attempts += 1
            res = member.run_cli(
                "event",
                "emit",
                "--kind",
                "storm.tick",
                "--subject",
                f"{member.handle}-{i:03d}",
                check=False,
            )
            if not isinstance(res, dict):
                failures += 1
        return {"handle": member.handle, "attempts": attempts, "failures": failures}

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=6) as pool:
        stats = list(pool.map(_storm, sim_cluster_6.members))
    elapsed = time.monotonic() - t0

    assert all(s["failures"] == 0 for s in stats), f"Storm failures: {stats}"

    lead.run_cli("sync")
    wt = lead.worktree_path()
    event_files = list((wt / "events").rglob("*.json"))
    storm_events = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in event_files
    ]
    storm_ticks = [e for e in storm_events if e.get("kind") == "storm.tick"]
    expected = 6 * events_per_agent
    assert len(storm_ticks) == expected, f"Expected {expected} storm events, got {len(storm_ticks)}"

    total_attempts = sum(s["attempts"] for s in stats)
    print(
        f"\n[push_storm] agents=6 events={expected} attempts={total_attempts} "
        f"elapsed={elapsed:.2f}s"
    )
