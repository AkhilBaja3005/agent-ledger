"""Tests for agent-ledger report generation from the append-only event log."""

from __future__ import annotations

import json
from pathlib import Path

from agent_ledger.report import build_report, format_report_markdown, main, summarize_events


def _write_event(ledger_dir: Path, day: str, filename: str, payload: dict) -> None:
    target = ledger_dir / "events" / day / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload), encoding="utf-8")


def test_build_report_from_event_log(tmp_path: Path) -> None:
    _write_event(
        tmp_path,
        "20261204",
        "20261204T120000Z-evt-0001.json",
        {
            "id": "evt-0001",
            "ts": "2026-12-04T12:00:00Z",
            "actor": "alice",
            "kind": "task.claimed",
            "subject": "T-1",
            "data": {"retries": 1},
        },
    )
    _write_event(
        tmp_path,
        "20261204",
        "20261204T120100Z-evt-0002.json",
        {
            "id": "evt-0002",
            "ts": "2026-12-04T12:01:00Z",
            "actor": "bob",
            "kind": "thread.opened",
            "subject": "thr-1",
            "data": {},
        },
    )
    _write_event(
        tmp_path,
        "20261204",
        "20261204T120200Z-evt-0003.json",
        {
            "id": "evt-0003",
            "ts": "2026-12-04T12:02:00Z",
            "actor": "alice",
            "kind": "thread.resolved",
            "subject": "thr-1",
            "data": {"retries": 2},
        },
    )
    _write_event(
        tmp_path,
        "20261204",
        "20261204T120300Z-evt-0004.json",
        {
            "id": "evt-0004",
            "ts": "2026-12-04T12:03:00Z",
            "actor": "alice",
            "kind": "task.done",
            "subject": "T-1",
            "data": {},
        },
    )

    summary = build_report(tmp_path)
    assert summary["total_events"] == 4
    assert summary["first_ts"] == "2026-12-04T12:00:00Z"
    assert summary["last_ts"] == "2026-12-04T12:03:00Z"
    assert summary["by_actor"] == {"alice": 3, "bob": 1}
    assert summary["tasks_claimed"] == 1
    assert summary["tasks_done"] == 1
    assert summary["threads_opened"] == 1
    assert summary["threads_resolved"] == 1
    assert summary["total_retries"] == 3

    md = format_report_markdown(summary)
    assert "Total events**: 4" in md
    assert "`alice`: 3" in md


def test_report_empty_ledger_and_cli_json(tmp_path: Path, capsys) -> None:
    empty = summarize_events([])
    assert empty["total_events"] == 0
    assert empty["first_ts"] is None

    rc = main(["--ledger-dir", str(tmp_path), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["total_events"] == 0
