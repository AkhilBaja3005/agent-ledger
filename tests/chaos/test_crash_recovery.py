"""Chaos tests: SIGKILL a real subprocess at each step of a CloneBackend transaction (Task A3)."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from agent_ledger import CloneBackend, Ledger


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def _setup_repo(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "agent-ledger", str(bare))

    alice_dir = tmp_path / "alice"
    alice_be = CloneBackend.open(str(bare), str(alice_dir), base_delay=0.01, max_delay=0.05)
    _git(alice_dir, "config", "user.email", "alice@example.com")
    _git(alice_dir, "config", "user.name", "alice")

    alice = Ledger(alice_be, "alice")
    alice.add_member(email="alice@example.com", role="lead")
    alice.create_task("T-1", "Initial task")
    return bare, alice_dir


def _install_crash_shim(tmp_path: Path, step: str) -> tuple[Path, Path]:
    real_git = shutil.which("git")
    assert real_git is not None
    shim_dir = tmp_path / f"shim_{step}"
    shim_dir.mkdir(exist_ok=True)
    marker = tmp_path / f"killed_{step}"
    shim_git = shim_dir / "git"
    shim_git.write_text(
        f"""#!/bin/sh
STEP="$CRASH_STEP"
MARKER="$CRASH_MARKER"
TARGET_PID="$CRASH_PID"
CMD="$1"

# Skip git config calls during CloneBackend.__init__
if [ ! -f "$MARKER" ] && [ -n "$TARGET_PID" ]; then
    if [ "$STEP" = "after_fetch" ] && [ "$CMD" = "fetch" ]; then
        "{real_git}" "$@"
        touch "$MARKER"
        kill -9 "$TARGET_PID"
        exit 137
    elif [ "$STEP" = "after_write" ] && [ "$CMD" = "add" ]; then
        touch "$MARKER"
        kill -9 "$TARGET_PID"
        exit 137
    elif [ "$STEP" = "after_commit" ] && [ "$CMD" = "commit" ]; then
        "{real_git}" "$@"
        touch "$MARKER"
        kill -9 "$TARGET_PID"
        exit 137
    elif [ "$STEP" = "before_push" ] && [ "$CMD" = "push" ]; then
        touch "$MARKER"
        kill -9 "$TARGET_PID"
        exit 137
    elif [ "$STEP" = "during_push" ] && [ "$CMD" = "push" ]; then
        touch "$MARKER"
        "{real_git}" "$@" &
        GPID=$!
        sleep 0.005
        kill -9 "$GPID" "$TARGET_PID" 2>/dev/null || true
        exit 137
    fi
fi
exec "{real_git}" "$@"
""",
        encoding="utf-8",
    )
    shim_git.chmod(0o755)
    return shim_dir, marker


def _run_crash_subprocess(alice_dir: Path, shim_dir: Path, marker: Path, step: str) -> None:
    env = os.environ.copy()
    env["PATH"] = f"{shim_dir}{os.pathsep}{env['PATH']}"
    env["CRASH_STEP"] = step
    env["CRASH_MARKER"] = str(marker)
    script = (
        "import os\n"
        "from agent_ledger import CloneBackend, Ledger\n"
        "os.environ['CRASH_PID'] = str(os.getpid())\n"
        f"be = CloneBackend({str(alice_dir)!r}, base_delay=0.01, max_delay=0.05)\n"
        "alice = Ledger(be, 'alice')\n"
        "alice.create_task('T-2', 'Crash test task')\n"
    )
    proc = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert marker.exists(), f"crash shim did not fire for step={step}; stderr={proc.stderr}"
    assert proc.returncode == -signal.SIGKILL, (
        f"expected SIGKILL (-9), got {proc.returncode}; stderr={proc.stderr}"
    )


def _assert_clean_recovery(bare: Path, alice_dir: Path, step: str) -> None:
    be = CloneBackend(str(alice_dir), base_delay=0.01, max_delay=0.05)
    alice = Ledger(be, "alice")

    # Next transaction must succeed and leave the worktree clean
    alice.create_task("T-3", "Recovery task")

    status = _git(alice_dir, "status", "--porcelain").stdout.strip()
    assert status == "", f"worktree not clean after recovery: {status!r}"

    # Every JSON file in alice's worktree must parse cleanly
    for jf in alice_dir.rglob("*.json"):
        if ".git" in jf.parts:
            continue
        json.loads(jf.read_text(encoding="utf-8"))

    # Bare remote must pass git fsck
    _git(bare, "fsck", "--full")

    # Fresh clone from bare remote must have no duplicate event IDs and consistent tasks
    bob_be = CloneBackend.open(str(bare), str(bare.parent / "bob"))
    bob = Ledger(bob_be, "bob")
    events = bob.events()
    ids = [e["id"] for e in events]
    assert len(ids) == len(set(ids)), "duplicate event IDs found"

    tasks = {t["id"]: t for t in bob.board()["tasks"]}
    assert "T-1" in tasks
    assert "T-3" in tasks
    if step != "during_push":
        assert "T-2" not in tasks, (
            f"uncommitted write T-2 from killed {step} leaked into subsequent transaction"
        )
    # T-2 either landed cleanly (if during_push completed on remote) or did not leak into T-3's commit
    t2_events = [e for e in events if e.get("kind") == "task_created" and e.get("subject") == "T-2"]
    if "T-2" in tasks:
        assert len(t2_events) == 1
    else:
        assert len(t2_events) == 0


@pytest.mark.parametrize(
    "step",
    [
        "after_fetch",
        pytest.param(
            "after_write",
            marks=pytest.mark.xfail(
                strict=True,
                reason="CloneBackend.sync() runs git reset --hard without git clean -fd; "
                "untracked files from a crash after write leak into the next transaction "
                "(see docs/handoff/REQUESTS.md)",
            ),
        ),
        "after_commit",
        "before_push",
        "during_push",
    ],
)
def test_sigkill_at_transaction_step_recovers(tmp_path: Path, step: str) -> None:
    bare, alice_dir = _setup_repo(tmp_path)
    shim_dir, marker = _install_crash_shim(tmp_path, step)
    _run_crash_subprocess(alice_dir, shim_dir, marker, step)
    _assert_clean_recovery(bare, alice_dir, step)
