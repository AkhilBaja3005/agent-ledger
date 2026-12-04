"""Missing brief scenarios exercised end-to-end through the `agent-ledger` CLI."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from tests.harness import SEVENTH_HANDLE, SimCluster, decode_invite_code, onboard, scan_for_credentials


@pytest.mark.cli
@pytest.mark.core
def test_fatima_offline_mid_negotiation_then_rejoin(tmp_path: Path) -> None:
    cluster = SimCluster.create(tmp_path, n=6)
    onboard(cluster)

    lead = cluster.lead
    bob = cluster.clones["bob"]
    fatima = cluster.clones["fatima"]

    lead.run_cli("task", "create", "--id", "T-ci", "--title", "CI pipeline")
    lead.run_cli("task", "create", "--id", "T-deploy", "--title", "Deploy script")

    # Fatima claims T-ci and posts intent with a short TTL, then goes offline
    fatima.run_cli("task", "claim", "T-ci", "--ttl-s", "4")
    fatima.run_cli("intent", "post", "--task", "T-ci", "--touch-paths", "src/ci/*", "--ttl-s", "4")

    bob.run_cli("task", "claim", "T-deploy")
    res = bob.run_cli("intent", "post", "--task", "T-deploy", "--touch-paths", "src/ci/deploy.py")
    tid = res["thread_id"]
    assert tid

    # Let fatima's claim and intent expire
    time.sleep(4.2)

    # Lead runs sync -> sweep releases T-ci and escalates the stalled/offline thread
    synced = lead.run_cli("sync")
    assert "T-ci" in synced["sweep"]["released"]
    assert tid in synced["sweep"]["escalated"]

    th = lead.run_cli("thread", "show", tid)["thread"]
    assert th["status"] == "escalated"

    # Lead resolves escalated thread; fatima rejoins, syncs, sees resolution, and re-claims T-ci
    lead.run_cli("resolve", tid, "--outcome", "proceed without fatima", "--rationale", "fatima offline")
    fatima.run_cli("sync")
    th_fatima = fatima.run_cli("thread", "show", tid)["thread"]
    assert th_fatima["status"] == "resolved"

    reclaimed = fatima.run_cli("task", "claim", "T-ci")
    assert reclaimed["task"]["claim"]["owner"] == "fatima"
    cluster.assert_all_main_untouched()


@pytest.mark.cli
@pytest.mark.core
def test_seventh_member_joins_mid_project_and_sees_full_history(tmp_path: Path) -> None:
    cluster = SimCluster.create(tmp_path, n=6)
    onboard(cluster)

    lead = cluster.lead
    bob = cluster.clones["bob"]
    chen = cluster.clones["chen"]

    lead.run_cli("task", "create", "--id", "T-api", "--title", "API")
    lead.run_cli("task", "create", "--id", "T-auth", "--title", "Auth")
    bob.run_cli("task", "claim", "T-api")
    chen.run_cli("task", "claim", "T-auth")
    bob.run_cli("intent", "post", "--task", "T-api", "--touch-paths", "src/api/**")
    res = chen.run_cli("intent", "post", "--task", "T-auth", "--touch-paths", "src/api/auth.py")
    tid = res["thread_id"]

    prop = bob.run_cli("propose", tid, "--plan", '{"T-auth": {"action": "defer", "until": "T-api"}}',
                       "--rationale", "API first")
    chen.run_cli("respond", tid, "accept", "--rev", prop["rev"], "--rationale", "agreed")
    bob.run_cli("handoff", "T-api", "--summary", "API done", "--contract", "GET /health")

    # Seventh member gus joins mid-project
    inv = lead.run_cli("invite", "--role", "member", "--email", f"{SEVENTH_HANDLE}@example.com")
    assert scan_for_credentials(decode_invite_code(inv["code"])) == []
    gus = cluster.add_clone(SEVENTH_HANDLE, role="member")
    gus.run_cli("join", inv["code"])

    status = gus.run_cli("status")["status"]
    assert len(status["members"]) == 7
    assert any(m["handle"] == SEVENTH_HANDLE for m in status["members"])

    tasks = {t["id"]: t for t in gus.run_cli("task", "list")["tasks"]}
    assert tasks["T-api"]["state"] == "done"

    threads = gus.run_cli("thread", "list")["threads"]
    assert any(t["id"] == tid and t["status"] == "resolved" for t in threads)

    rep = gus.run_cli("report")
    assert rep["total_events"] >= 10
    assert rep["outcomes"].get("accepted", 0) == 1
    assert rep["handoffs"]["count"] == 1
    cluster.assert_all_main_untouched()


@pytest.mark.cli
@pytest.mark.core
def test_three_party_overlap_cli(tmp_path: Path) -> None:
    cluster = SimCluster.create(tmp_path, n=4)
    onboard(cluster)

    lead = cluster.lead
    bob, chen, dana = cluster.clones["bob"], cluster.clones["chen"], cluster.clones["dana"]

    for tid in ("T-b", "T-c", "T-d"):
        lead.run_cli("task", "create", "--id", tid, "--title", tid)

    bob.run_cli("task", "claim", "T-b")
    chen.run_cli("task", "claim", "T-c")
    dana.run_cli("task", "claim", "T-d")

    bob.run_cli("intent", "post", "--task", "T-b", "--touch-paths", "src/mod/*")
    chen.run_cli("intent", "post", "--task", "T-c", "--touch-paths", "src/mod/x.py")
    r3 = dana.run_cli("intent", "post", "--task", "T-d", "--touch-paths", "src/mod/y.py")
    tid = r3["thread_id"]
    assert tid

    th = lead.run_cli("thread", "show", tid)["thread"]
    assert set(th["participants"]) == {"bob", "chen", "dana"}

    p1 = bob.run_cli("propose", tid, "--plan", '{"T-c": {"action": "defer", "until": "T-b"}}',
                     "--rationale", "serialize C behind B")
    r_chen = chen.run_cli("respond", tid, "accept", "--rev", p1["rev"], "--rationale", "ok")
    assert r_chen["status"] == "open"  # dana has not accepted yet

    r_dana = dana.run_cli(
        "respond", tid, "counter", "--rev", p1["rev"],
        "--plan", '{"T-d": {"action": "keep"}}',
        "--rationale", "keep D parallel",
    )
    assert r_dana["status"] == "open"
    rev2 = r_dana["rev"]

    bob.run_cli("respond", tid, "accept", "--rev", rev2, "--rationale", "ok")
    final = chen.run_cli("respond", tid, "accept", "--rev", rev2, "--rationale", "ok")
    assert final["status"] == "resolved"
    cluster.assert_all_main_untouched()


@pytest.mark.cli
@pytest.mark.core
def test_chain_dependencies_cli(tmp_path: Path) -> None:
    cluster = SimCluster.create(tmp_path, n=5)
    onboard(cluster)

    chen, dana, eli = cluster.clones["chen"], cluster.clones["dana"], cluster.clones["eli"]
    chen.run_cli("task", "create", "--id", "T-c", "--title", "Step 1")
    dana.run_cli("task", "create", "--id", "T-d", "--title", "Step 2", "--deps", "T-c")
    eli.run_cli("task", "create", "--id", "T-e", "--title", "Step 3", "--deps", "T-d")

    initial = {t["id"]: t for t in eli.run_cli("task", "list")["tasks"]}
    assert initial["T-c"]["state"] == "open"
    assert initial["T-d"]["state"] == "blocked"
    assert initial["T-e"]["state"] == "blocked"

    chen.run_cli("task", "claim", "T-c")
    h1 = chen.run_cli("handoff", "T-c", "--summary", "step 1 complete", "--contract", "schema v1")
    assert h1["unblocked"] == ["T-d"]

    after_c = {t["id"]: t for t in eli.run_cli("task", "list")["tasks"]}
    assert after_c["T-d"]["state"] == "open"
    assert after_c["T-e"]["state"] == "blocked"

    dana.run_cli("task", "claim", "T-d")
    h2 = dana.run_cli("handoff", "T-d", "--summary", "step 2 complete")
    assert h2["unblocked"] == ["T-e"]

    eli.run_cli("task", "claim", "T-e")
    h3 = eli.run_cli("handoff", "T-e", "--summary", "step 3 complete")
    assert h3["unblocked"] == []
    cluster.assert_all_main_untouched()


@pytest.mark.cli
@pytest.mark.core
def test_stale_state_race_cli(tmp_path: Path) -> None:
    cluster = SimCluster.create(tmp_path, n=2)
    onboard(cluster)

    alice = cluster.lead
    bob = cluster.clones["bob"]

    alice.run_cli("task", "create", "--id", "T-a", "--title", "A")
    bob.run_cli("task", "create", "--id", "T-b", "--title", "B")
    alice.run_cli("task", "claim", "T-a")
    bob.run_cli("task", "claim", "T-b")

    alice.run_cli("intent", "post", "--task", "T-a", "--touch-paths", "src/api/*")
    tid = bob.run_cli("intent", "post", "--task", "T-b", "--touch-paths", "src/api/v2.py")["thread_id"]

    p1 = bob.run_cli("propose", tid, "--plan", '{"T-b": {"action": "keep"}}', "--rationale", "v1")
    old_rev = p1["rev"]

    # Alice counters, advancing the proposal rev
    p2 = alice.run_cli(
        "respond", tid, "counter", "--rev", old_rev,
        "--plan", '{"T-a": {"action": "keep"}}', "--rationale", "v2",
    )
    new_rev = p2["rev"]
    assert new_rev != old_rev

    # Bob acts on the stale rev -> rejected with code "stale"
    stale_proc = bob.run_cli("respond", tid, "accept", "--rev", old_rev, "--rationale", "late", check=False)
    assert stale_proc.returncode != 0
    assert '"code": "stale"' in stale_proc.stdout

    # Bob re-reads thread and accepts current rev -> resolved
    fresh = bob.run_cli("thread", "show", tid)["thread"]
    assert fresh["proposal"]["rev"] == new_rev
    done = bob.run_cli("respond", tid, "accept", "--rev", new_rev, "--rationale", "ok now")
    assert done["status"] == "resolved"
    cluster.assert_all_main_untouched()
