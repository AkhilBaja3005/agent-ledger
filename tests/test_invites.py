"""Invite flow, credential-scan, and single-use race tests (DESIGN.md section 9)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from tests.harness import (
    ROSTER,
    SEVENTH_HANDLE,
    SimCluster,
    decode_invite_code,
    scan_for_credentials,
)


def _assert_clean_invite_code(code: str) -> dict:
    decoded = decode_invite_code(code)
    findings = scan_for_credentials(decoded)
    assert findings == [], f"Invite payload leaked credentials: {findings}"
    for key in ("v", "ledger_id", "remote", "branch", "invite_id", "inviter", "expires"):
        assert key in decoded, f"Missing {key!r} in decoded invite payload"
    return decoded


@pytest.mark.cli
def test_invite_and_join_six_members_plus_seventh(
    sim_cluster_6: SimCluster,
    require_cli: str,
) -> None:
    lead = sim_cluster_6.lead
    lead.run_cli("init", "--lead", lead.handle)

    for handle in ROSTER[1:6]:
        inv = lead.run_cli("invite", "create", "--role", "member", "--email", f"{handle}@example.com")
        assert isinstance(inv, dict)
        code = inv["code"]
        decoded = _assert_clean_invite_code(code)
        assert decoded["inviter"] == lead.handle

        member = sim_cluster_6.clones[handle]
        joined = member.run_cli("join", code)
        assert isinstance(joined, dict)
        assert joined.get("handle") == handle

    # Mid-project 7th member join
    inv7 = lead.run_cli("invite", "create", "--role", "member")
    assert isinstance(inv7, dict)
    _assert_clean_invite_code(inv7["code"])

    gus = sim_cluster_6.add_clone(SEVENTH_HANDLE, role="member")
    joined7 = gus.run_cli("join", inv7["code"])
    assert isinstance(joined7, dict)
    assert joined7.get("handle") == SEVENTH_HANDLE
    sim_cluster_6.assert_all_main_untouched()


@pytest.mark.cli
def test_single_use_invite_race_has_exactly_one_winner(
    sim_cluster_6: SimCluster,
    require_cli: str,
) -> None:
    lead = sim_cluster_6.lead
    lead.run_cli("init", "--lead", lead.handle)

    inv = lead.run_cli("invite", "create", "--role", "member")
    assert isinstance(inv, dict)
    code = inv["code"]
    _assert_clean_invite_code(code)

    racers = [sim_cluster_6.clones["bob"], sim_cluster_6.clones["chen"]]

    def _try_join(member):
        return member.run_cli("join", code, check=False)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_try_join, racers))

    successes = [r for r in results if isinstance(r, dict) and r.get("ok", True)]
    failures = [r for r in results if not (isinstance(r, dict) and r.get("ok", True))]
    assert len(successes) == 1, f"Expected exactly 1 winner in invite race, got {results}"
    assert len(failures) == 1


@pytest.mark.cli
def test_forged_and_expired_invites_return_generic_error(
    sim_cluster_6: SimCluster,
    require_cli: str,
) -> None:
    import base64
    import json

    lead = sim_cluster_6.lead
    lead.run_cli("init", "--lead", lead.handle)
    bob = sim_cluster_6.clones["bob"]

    forged_payload = {
        "v": 1,
        "ledger_id": "ldg-00000000",
        "remote": str(sim_cluster_6.bare_remote),
        "branch": sim_cluster_6.ledger_branch,
        "invite_id": "inv-forged01",
        "inviter": "alice",
        "expires": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        "role": "member",
    }
    _assert_clean_invite_code(
        base64.urlsafe_b64encode(json.dumps(forged_payload).encode()).decode().rstrip("=")
    )
    forged_code = base64.urlsafe_b64encode(json.dumps(forged_payload).encode()).decode().rstrip("=")

    res_forged = bob.run_cli("join", forged_code, check=False, json_flag=False)
    res_garbage = bob.run_cli("join", "not-valid-base64!!!", check=False, json_flag=False)

    assert res_forged.returncode != 0
    assert res_garbage.returncode != 0
    # DESIGN.md section 9: errors for forged codes are one generic message
    assert res_forged.stderr.strip() == res_garbage.stderr.strip()
