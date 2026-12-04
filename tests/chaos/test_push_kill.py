"""Chaos test: SIGKILL git push mid-run and verify ledger consistency after retry."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from agent_ledger import CloneBackend, Ledger


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def test_sigkill_git_push_mid_run_recovers_on_retry(tmp_path: Path, monkeypatch) -> None:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "agent-ledger", str(bare))

    alice_be = CloneBackend.open(str(bare), str(tmp_path / "alice"), base_delay=0.01, max_delay=0.05)
    _git(tmp_path / "alice", "config", "user.email", "alice@example.com")
    _git(tmp_path / "alice", "config", "user.name", "alice")

    alice = Ledger(alice_be, "alice")
    alice.add_member(email="alice@example.com", role="lead")
    alice.create_task("T-1", "Initial task")

    # Install a git shim that SIGKILLs itself on the very first `git push`
    real_git = shutil.which("git")
    assert real_git is not None
    shim_dir = tmp_path / "shim_bin"
    shim_dir.mkdir()
    marker = tmp_path / "killed_once"
    shim_git = shim_dir / "git"
    shim_git.write_text(
        f"""#!/bin/sh
if [ "$1" = "push" ] && [ ! -f "{marker}" ]; then
    touch "{marker}"
    kill -9 $$
fi
exec "{real_git}" "$@"
""",
        encoding="utf-8",
    )
    shim_git.chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim_dir}{os.pathsep}{os.environ['PATH']}")

    claimed = alice.claim("T-1")
    assert marker.exists(), "git push shim should have triggered SIGKILL once"
    assert claimed["status"] == "claimed"
    assert claimed["claim"]["owner"] == "alice"
    assert alice_be.stats["rejected"] >= 1

    # Verify fresh clone sees consistent ledger and bare remote passes git fsck
    bob_be = CloneBackend.open(str(bare), str(tmp_path / "bob"))
    bob = Ledger(bob_be, "bob")
    board = bob.board()
    tasks = {t["id"]: t for t in board["tasks"]}
    assert tasks["T-1"]["status"] == "claimed"
    assert tasks["T-1"]["claim"]["owner"] == "alice"

    fsck = _git(bare, "fsck", "--full")
    assert fsck.returncode == 0

    # Every JSON file in bob's checkout must parse cleanly
    for jf in (tmp_path / "bob").rglob("*.json"):
        if ".git" in jf.parts:
            continue
        json.loads(jf.read_text(encoding="utf-8"))
