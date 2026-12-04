"""Tests for report.py reading compacted archive/events-*.jsonl files (Task A1)."""
from __future__ import annotations

import json
from pathlib import Path

from agent_ledger.report import build_report, load_events_from_dir
from tests.core_cluster import Cluster


def test_report_matches_after_compact(tmp_path):
    c = Cluster("git", tmp_path, 3)
    a, b, ch, clk = c["alice"], c["bob"], c["chen"], c.clock
    a.create_task("AUTH", "auth")
    b.create_task("LOGIN", "login", deps=["AUTH"])
    a.claim("AUTH")
    b.claim("LOGIN")
    clk.advance(seconds=10)
    a.post_intent("AUTH", ["src/auth/*"])
    tid = b.post_intent("LOGIN", ["src/auth/login.py"])["thread"]["id"]
    clk.advance(seconds=20)
    th = b.propose(tid, {"LOGIN": {"action": "keep"}}, "mine")
    th = a.respond(
        tid, "counter", "serialise", th["proposal"]["rev"],
        plan={"LOGIN": {"action": "defer", "until": "AUTH"}},
    )
    clk.advance(seconds=30)
    b.respond(tid, "accept", "ok", th["proposal"]["rev"])
    clk.advance(seconds=100)
    a.handoff("AUTH", "done")
    clk.advance(seconds=5)
    ch.create_task("DOCS", "docs", deps=["AUTH"])
    ch.claim("DOCS")
    a.events()  # pull latest events into alice's worktree before pre-compact report

    wt = Path(c.backends["alice"].path)
    pre = build_report(wt)

    clk.advance(days=45)
    res = a.compact(older_than_days=30)
    assert res["events"] > 0
    assert list((wt / "archive").glob("events-*.jsonl"))

    post = build_report(wt)
    for key in (
        "intents",
        "conflicts_detected",
        "negotiations_opened",
        "outcomes",
        "threads_countered",
        "rounds",
        "time_to_resolution_s",
        "claims",
        "blocked",
        "handoffs",
        "flags",
    ):
        assert post[key] == pre[key], f"mismatch in {key}"
    assert post["by_kind"].get("compacted") == 1
    assert post["total_events"] == pre["total_events"] + 1


def test_load_events_from_dir_deduplicates_sorts_and_handles_archive_only(tmp_path):
    wt = tmp_path / "wt"
    ev_dir = wt / "events" / "20260101"
    arch_dir = wt / "archive"
    ev_dir.mkdir(parents=True)
    arch_dir.mkdir(parents=True)

    e1 = {"id": "e1", "ts": "2026-01-01T00:00:01Z", "actor": "a", "kind": "claim", "subject": "T1", "data": {}}
    e2 = {"id": "e2", "ts": "2026-01-01T00:00:02Z", "actor": "a", "kind": "intent", "subject": "T1", "data": {}}
    e3 = {"id": "e3", "ts": "2026-01-01T00:00:03Z", "actor": "b", "kind": "handoff", "subject": "T1", "data": {}}

    # e2 appears in both events/ and archive/
    (ev_dir / "e2.json").write_text(json.dumps(e2), encoding="utf-8")
    (ev_dir / "e3.json").write_text(json.dumps(e3), encoding="utf-8")
    (arch_dir / "events-202601.jsonl").write_text(
        json.dumps(e2) + "\nnot-valid-json\n" + json.dumps(e1) + "\n",
        encoding="utf-8",
    )

    loaded = load_events_from_dir(wt)
    assert [e["id"] for e in loaded] == ["e1", "e2", "e3"]

    # Archive-only directory (no events/ directory at all)
    wt2 = tmp_path / "wt2"
    (wt2 / "archive").mkdir(parents=True)
    (wt2 / "archive" / "events-202601.jsonl").write_text(json.dumps(e1) + "\n", encoding="utf-8")
    assert [e["id"] for e in load_events_from_dir(wt2)] == ["e1"]
