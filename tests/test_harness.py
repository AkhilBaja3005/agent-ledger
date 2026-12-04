"""Smoke tests for the simulation harness itself."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from tests.harness import (
    LEAD_HANDLE,
    ROSTER,
    SEVENTH_HANDLE,
    SimCluster,
    decode_invite_code,
    scan_for_credentials,
)


def test_sim_cluster_parameterised(sim_cluster: SimCluster) -> None:
    assert len(sim_cluster.clones) in (2, 6, 10)
    assert sim_cluster.lead.handle == LEAD_HANDLE
    sim_cluster.assert_all_main_untouched()
    for handle, clone in sim_cluster.clones.items():
        assert clone.email == f"{handle}@example.com"
        assert clone.git("config", "user.email").stdout.strip() == clone.email


def test_sim_cluster_six_plus_seventh_join(tmp_path: Path) -> None:
    cluster = SimCluster.create(tmp_path, n=6)
    assert list(cluster.clones.keys()) == list(ROSTER[:6])
    gus = cluster.add_clone(SEVENTH_HANDLE, role="member")
    assert gus.handle == "gus"
    assert gus.email == "gus@example.com"
    cluster.assert_all_main_untouched()


def test_invite_credential_scanner_detects_secrets() -> None:
    clean_payload = {
        "v": 1,
        "ledger_id": "ldg-1234abcd",
        "remote": "file:///tmp/remote.git",
        "branch": "agent-ledger",
        "invite_id": "inv-1234abcd",
        "inviter": "alice",
        "expires": "2026-12-05T12:00:00Z",
        "role": "member",
    }
    encoded = base64.urlsafe_b64encode(json.dumps(clean_payload).encode()).decode().rstrip("=")
    decoded = decode_invite_code(encoded)
    assert scan_for_credentials(decoded) == []

    dirty_payload = {**clean_payload, "token": "ghp_1234567890abcdef"}
    findings = scan_for_credentials(dirty_payload)
    assert len(findings) >= 2
