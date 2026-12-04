"""Chaos test: corrupted JSON file in the ledger (readers skip with clear error, no crash)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agent_ledger import CloneBackend, Ledger
from agent_ledger.report import build_report, load_events_from_dir


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def test_report_skips_corrupted_event_json(tmp_path: Path) -> None:
    events_dir = tmp_path / "events" / "20260601"
    events_dir.mkdir(parents=True)
    (events_dir / "20260601T120000000Z-ok1.json").write_text(
        json.dumps({
            "id": "ok1",
            "ts": "2026-06-01T12:00:00.000Z",
            "actor": "alice",
            "kind": "task_created",
            "subject": "T-1",
            "data": {"deps": [], "attempt": 0},
        }),
        encoding="utf-8",
    )
    (events_dir / "20260601T120001000Z-bad.json").write_text("{corrupt json", encoding="utf-8")

    loaded = load_events_from_dir(tmp_path)
    assert len(loaded) == 1
    assert loaded[0]["id"] == "ok1"

    summary = build_report(tmp_path)
    assert summary["total_events"] == 1


@pytest.mark.xfail(
    reason="backend.py Tx.get/Tx.list raises json.JSONDecodeError on corrupted JSON instead of skipping with a clear error",
    strict=True,
)
def test_ledger_readers_skip_corrupted_task_json_without_crashing(tmp_path: Path, capsys) -> None:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "agent-ledger", str(bare))

    alice_be = CloneBackend.open(str(bare), str(tmp_path / "alice"))
    _git(tmp_path / "alice", "config", "user.email", "alice@example.com")
    _git(tmp_path / "alice", "config", "user.name", "alice")

    alice = Ledger(alice_be, "alice")
    alice.add_member(email="alice@example.com", role="lead")
    alice.create_task("T-1", "Valid task")

    # Commit a corrupted task JSON file directly on the ledger branch
    corrupt_path = tmp_path / "alice" / "tasks" / "T-corrupt.json"
    corrupt_path.write_text("{not valid json", encoding="utf-8")
    _git(tmp_path / "alice", "add", "tasks/T-corrupt.json")
    _git(tmp_path / "alice", "commit", "-qm", "inject corrupt json")
    _git(tmp_path / "alice", "push", "-q", "origin", "HEAD:agent-ledger")

    board = alice.board()
    assert [t["id"] for t in board["tasks"]] == ["T-1"]
    captured = capsys.readouterr()
    assert "T-corrupt.json" in (captured.err + captured.out)
