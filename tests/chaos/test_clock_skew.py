"""Chaos test: +/- 10 minute clock skew on one member (tie-break, expiry, doctor)."""
from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent_ledger import CloneBackend, Ledger
from agent_ledger.errors import ClaimLost
from tests.harness import SimCluster, onboard


class _FixedClock:
    def __init__(self, t: datetime):
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True, env=env)


def test_clock_skew_tiebreak_minus_and_plus_10m(tmp_path: Path) -> None:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "agent-ledger", str(bare))

    t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    alice_clk = _FixedClock(t0)
    bob_clk = _FixedClock(t0 - timedelta(minutes=10))   # -10m behind
    chen_clk = _FixedClock(t0 + timedelta(minutes=10))  # +10m ahead

    alice_be = CloneBackend.open(str(bare), str(tmp_path / "alice"), clock=alice_clk)
    bob_be = CloneBackend.open(str(bare), str(tmp_path / "bob"), clock=bob_clk)
    chen_be = CloneBackend.open(str(bare), str(tmp_path / "chen"), clock=chen_clk)
    for h in ("alice", "bob", "chen"):
        _git(tmp_path / h, "config", "user.email", f"{h}@example.com")
        _git(tmp_path / h, "config", "user.name", h)

    alice = Ledger(alice_be, "alice")
    bob = Ledger(bob_be, "bob")
    chen = Ledger(chen_be, "chen")
    alice.add_member(email="alice@example.com", role="lead")
    bob.add_member(email="bob@example.com", role="member")
    chen.add_member(email="chen@example.com", role="member")

    # Case 1: -10m skew on bob -> bob's claim timestamp is earlier even though he claims second
    alice.create_task("T-1", "Alice task")
    alice.create_task("T-2", "Bob task")
    alice.claim("T-1")
    bob.claim("T-2")
    alice.post_intent("T-1", touch_paths=["src/a.py"])
    res1 = bob.post_intent("T-2", touch_paths=["src/a.py"])
    dec1 = alice.tiebreak(res1["thread"]["id"], force=True)
    assert dec1["plan"]["T-1"]["action"] == "defer"
    assert dec1["plan"]["T-1"]["until"] == "T-2"

    # Case 2: +10m skew on chen -> alice's claim timestamp is earlier, alice wins tie-break
    alice.create_task("T-3", "Alice task 2")
    alice.create_task("T-4", "Chen task")
    alice.claim("T-3")
    chen.claim("T-4")
    alice.post_intent("T-3", touch_paths=["src/b.py"])
    res2 = chen.post_intent("T-4", touch_paths=["src/b.py"])
    dec2 = alice.tiebreak(res2["thread"]["id"], force=True)
    assert dec2["plan"]["T-4"]["action"] == "defer"
    assert dec2["plan"]["T-4"]["until"] == "T-3"


def test_clock_skew_expiry_10m(tmp_path: Path) -> None:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "agent-ledger", str(bare))

    t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    alice_clk = _FixedClock(t0)
    bob_clk = _FixedClock(t0 + timedelta(minutes=10))  # +10m ahead

    alice_be = CloneBackend.open(str(bare), str(tmp_path / "alice"), clock=alice_clk)
    bob_be = CloneBackend.open(str(bare), str(tmp_path / "bob"), clock=bob_clk)
    for h in ("alice", "bob"):
        _git(tmp_path / h, "config", "user.email", f"{h}@example.com")
        _git(tmp_path / h, "config", "user.name", h)

    alice = Ledger(alice_be, "alice")
    bob = Ledger(bob_be, "bob")
    alice.add_member(email="alice@example.com", role="lead")
    bob.add_member(email="bob@example.com", role="member")

    # Alice claims T-1 with 5-minute TTL; bob (+10m ahead) sees it as already expired
    alice.create_task("T-1", "Short TTL task")
    alice.claim("T-1", ttl_s=300)
    reclaimed = bob.claim("T-1", ttl_s=300)
    assert reclaimed["claim"]["owner"] == "bob"

    # Bob (+10m) claims T-2 with 5-minute TTL (expires at t0+15m);
    # Alice at t0+6m still sees it as active and loses claim race
    bob.create_task("T-2", "Skewed future expiry")
    bob.claim("T-2", ttl_s=300)
    alice_clk.t = t0 + timedelta(minutes=6)
    try:
        alice.claim("T-2")
        raise AssertionError("Expected ClaimLost while bob's skewed claim is still valid")
    except ClaimLost as exc:
        assert exc.owner == "bob"


def test_clock_skew_doctor_warns_on_future_commit(tmp_path: Path) -> None:
    cluster = SimCluster.create(tmp_path, n=2)
    onboard(cluster)

    bob = cluster.clones["bob"]
    alice = cluster.clones["alice"]

    # Bob makes a commit on the ledger branch with committer date +10 minutes in the future
    future = (datetime.now(timezone.utc) + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    wt = bob.worktree_path()
    (wt / "skew_probe.txt").write_text("probe\n", encoding="utf-8")
    env = os.environ.copy()
    env["GIT_AUTHOR_DATE"] = future
    env["GIT_COMMITTER_DATE"] = future
    _git(wt, "add", "skew_probe.txt", env=env)
    _git(wt, "commit", "-qm", "skewed commit", env=env)
    _git(wt, "push", "-q", "origin", f"HEAD:{bob.ledger_branch}", env=env)

    doc = alice.run_cli("doctor")
    checks = {c["name"]: c for c in doc["checks"]}
    assert checks["clock"]["status"] == "warn"
    assert "future" in checks["clock"]["detail"]
