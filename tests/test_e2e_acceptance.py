"""End-to-end 6-person + 7th-join acceptance scenario (brief section 10)."""

from __future__ import annotations

import pytest

from tests.harness import ROSTER, SEVENTH_HANDLE, SimCluster, decode_invite_code, scan_for_credentials


@pytest.mark.cli
@pytest.mark.core
def test_six_person_end_to_end_acceptance_scenario(
    sim_cluster_6: SimCluster,
    require_core: dict,
    require_cli: str,
) -> None:
    """Full workflow: init -> 5 invites -> overlapping intents -> negotiate -> 7th join -> report."""
    lead = sim_cluster_6.lead
    lead.run_cli("init", "--lead", lead.handle)

    # 1. Invite & join bob, chen, dana, eli, fatima
    for handle in ROSTER[1:6]:
        inv = lead.run_cli("invite", "create", "--role", "member", "--email", f"{handle}@example.com")
        decoded = decode_invite_code(inv["code"])
        assert scan_for_credentials(decoded) == []
        sim_cluster_6.clones[handle].run_cli("join", inv["code"])

    # 2. Create tasks & dependencies
    lead.run_cli("task", "create", "--id", "T-api", "--title", "API router")
    lead.run_cli("task", "create", "--id", "T-auth", "--title", "Auth middleware")
    lead.run_cli("task", "create", "--id", "T-ui", "--title", "UI integration", "--deps", "T-api")

    # 3. Claim & post overlapping intents on src/api/**
    bob = sim_cluster_6.clones["bob"]
    chen = sim_cluster_6.clones["chen"]
    bob.run_cli("task", "claim", "T-api")
    chen.run_cli("task", "claim", "T-auth")
    bob.run_cli("intent", "post", "--task", "T-api", "--touch-paths", "src/api/**")
    res = chen.run_cli("intent", "post", "--task", "T-auth", "--touch-paths", "src/api/auth.py")
    assert res.get("thread_id")

    # 4. Mid-project 7th member join
    inv7 = lead.run_cli("invite", "create", "--role", "member")
    assert scan_for_credentials(decode_invite_code(inv7["code"])) == []
    gus = sim_cluster_6.add_clone(SEVENTH_HANDLE, role="member")
    gus.run_cli("join", inv7["code"])

    # 5. Report from append-only event log
    report = lead.run_cli("report")
    assert isinstance(report, dict)
    assert report.get("total_events", 0) > 0

    sim_cluster_6.assert_all_main_untouched()
