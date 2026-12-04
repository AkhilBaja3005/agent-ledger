"""Tests for read-only PR coordination check (`agent_ledger.prcheck`)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from agent_ledger import GitBackend, Ledger
from agent_ledger.prcheck import COMMENT_MARKER, check_pr, format_pr_comment, main


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def _setup_scratch_ledger(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    seed = tmp_path / "_seed"
    _git(tmp_path, "clone", "-q", str(bare), str(seed))
    _git(seed, "config", "user.name", "seed")
    _git(seed, "config", "user.email", "seed@example.com")
    (seed / "README.md").write_text("# Scratch\n", encoding="utf-8")
    _git(seed, "add", "README.md")
    _git(seed, "commit", "-qm", "init")
    _git(seed, "push", "-q", "origin", "main")

    alice_repo = tmp_path / "alice"
    bob_repo = tmp_path / "bob"
    for h, repo in (("alice", alice_repo), ("bob", bob_repo)):
        _git(tmp_path, "clone", "-q", str(bare), str(repo))
        _git(repo, "config", "user.name", h)
        _git(repo, "config", "user.email", f"{h}@example.com")

    alice_be = GitBackend(alice_repo)
    alice_be.create_branch()
    bob_be = GitBackend(bob_repo)
    bob_be.attach()

    alice = Ledger(alice_be, "alice")
    bob = Ledger(bob_be, "bob")
    alice.add_member(email="alice@example.com", role="lead")
    bob.add_member(email="bob@example.com", role="member")

    alice.create_task("T-auth", "Auth module")
    bob.create_task("T-login", "Login endpoint", deps=["T-auth"])
    alice.claim("T-auth")
    bob.claim("T-login")

    alice.post_intent("T-auth", touch_paths=["src/auth/*"])
    res = bob.post_intent("T-login", touch_paths=["src/auth/login.py"])
    tid = res["thread"]["id"]
    th = bob.propose(tid, {"T-login": {"action": "defer", "until": "T-auth"}}, "wait for auth")
    alice.respond(tid, "accept", "agreed", th["proposal"]["rev"])

    alice_be.sync()
    return alice_be.wt, bare


def test_prcheck_reports_peer_claims_and_decisions_warn_and_fail(tmp_path: Path, capsys) -> None:
    wt, _ = _setup_scratch_ledger(tmp_path)

    # Bob opens a PR touching src/auth/session.py (claimed by alice's T-auth)
    res = check_pr(wt, ["src/auth/session.py", "docs/notes.md"], author="bob")
    assert res["has_conflicts"] is True
    assert len(res["conflicts"]) == 1
    assert res["conflicts"][0]["owner"] == "alice"
    assert res["conflicts"][0]["task"] == "T-auth"
    assert len(res["decisions"]) == 1
    assert res["decisions"][0]["outcome"] == "accepted"

    comment = format_pr_comment(res, mode="warn")
    assert COMMENT_MARKER in comment
    assert "src/auth/session.py" in comment
    assert "alice" in comment
    assert "T-auth" in comment

    # Warn mode returns 0 even with conflicts
    rc_warn = main(["--ledger-dir", str(wt), "--files", "src/auth/session.py", "--author", "bob", "--mode", "warn"])
    assert rc_warn == 0

    # Fail mode returns 1 when conflicts exist
    comment_out = tmp_path / "comment.md"
    rc_fail = main([
        "--ledger-dir", str(wt),
        "--files", "src/auth/session.py",
        "--author", "bob",
        "--mode", "fail",
        "--comment-out", str(comment_out),
    ])
    assert rc_fail == 1
    assert COMMENT_MARKER in comment_out.read_text(encoding="utf-8")

    # Author's own claimed path is not flagged against themselves
    rc_own = main([
        "--ledger-dir", str(wt),
        "--files", "src/auth/session.py",
        "--author", "alice",
        "--mode", "fail",
        "--json",
    ])
    assert rc_own == 0
    capsys.readouterr()
    # Verify JSON output on a clean call
    rc_json = main(["--ledger-dir", str(wt), "--files", "README.md", "--author", "bob", "--json"])
    assert rc_json == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["has_conflicts"] is False
