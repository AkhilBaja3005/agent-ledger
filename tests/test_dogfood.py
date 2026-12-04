"""Tests for A4 dogfood survey and comparison scripts."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from agent_ledger.report import summarize_events


def test_dogfood_survey_and_compare_on_synthetic_scenario(tmp_path: Path) -> None:
    survey_md = tmp_path / "dogfood-week.md"
    subprocess.run(
        [sys.executable, "scripts/dogfood_survey.py", "--week-start", "2026-12-01", "--out", str(survey_md)],
        check=True,
    )
    text = survey_md.read_text(encoding="utf-8")
    assert "agent-ledger Weekly Dogfood Log (2026-12-01)" in text

    # Fill in a synthetic hand log matching 2 actors and 1 detected conflict
    survey_json = tmp_path / "dogfood-filled.json"
    survey_json.write_text(
        json.dumps({
            "week_start": "2026-12-01",
            "team_size": 2,
            "participants": ["alice", "bob"],
            "collisions_noticed": 1,
            "negotiations_observed": 1,
            "escalations_observed": 0,
            "wasted_work_incidents": 0,
            "surprises": ["git push retried once"],
            "protocol_bypasses": [],
            "go_no_go": "go",
        }),
        encoding="utf-8",
    )

    events = [
        {"id": "e1", "ts": "2026-12-01T10:00:00.000Z", "actor": "alice", "kind": "intent", "subject": "T-1", "data": {"attempt": 0}},
        {"id": "e2", "ts": "2026-12-01T10:01:00.000Z", "actor": "bob", "kind": "conflict", "subject": "T-2", "data": {"thread": "thr-1", "reasons": ["path"], "attempt": 1}},
        {"id": "e3", "ts": "2026-12-01T10:01:00.000Z", "actor": "bob", "kind": "negotiation_opened", "subject": "thr-1", "data": {"participants": ["alice", "bob"], "tasks": ["T-1", "T-2"], "attempt": 1}},
        {"id": "e4", "ts": "2026-12-01T10:02:00.000Z", "actor": "alice", "kind": "resolved", "subject": "thr-1", "data": {"outcome": "accepted", "decision": "dec-1", "rounds": 1, "human": False, "tasks": ["T-1", "T-2"], "attempt": 0}},
    ]
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps(summarize_events(events)), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, "scripts/dogfood_compare.py", "--survey", str(survey_json), "--report", str(report_path), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    cmp = json.loads(proc.stdout)
    assert cmp["go_no_go"] == "go"
    assert len(cmp["agreements"]) == 4
    assert cmp["gaps"] == []

    # Also verify markdown output from the generated .md template (with gaps because 0 collisions vs 1 in report)
    proc_md = subprocess.run(
        [sys.executable, "scripts/dogfood_compare.py", "--survey", str(survey_md), "--report", str(report_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "# Dogfood Comparison (2026-12-01)" in proc_md.stdout
    assert "## Gaps & Signals" in proc_md.stdout
