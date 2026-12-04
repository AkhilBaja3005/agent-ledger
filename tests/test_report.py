"""Report numbers are checked against a scripted scenario with a fake clock (exact values)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_ledger.errors import ClaimLost
from agent_ledger.report import build_report, format_report_markdown, main, summarize_events
from tests.core_cluster import Cluster


@pytest.fixture
def scenario(tmp_path):
    c = Cluster("memory", tmp_path, 3)  # alice(lead), bob, chen
    a, b, ch, clk = c["alice"], c["bob"], c["chen"], c.clock
    a.create_task("AUTH", "auth")
    b.create_task("LOGIN", "login", deps=["AUTH"])
    a.create_task("DOCS", "docs", deps=["AUTH"])
    a.claim("AUTH")
    b.claim("LOGIN")
    with pytest.raises(ClaimLost):
        ch.claim("AUTH")
    clk.advance(seconds=10)
    a.post_intent("AUTH", ["src/auth/*"])
    tid = b.post_intent("LOGIN", ["src/auth/login.py"])["thread"]["id"]           # opened at +10s
    clk.advance(seconds=20)
    th = b.propose(tid, {"LOGIN": {"action": "keep"}}, "mine")
    th = a.respond(tid, "counter", "serialise", th["proposal"]["rev"],
                   plan={"LOGIN": {"action": "defer", "until": "AUTH"}})
    clk.advance(seconds=30)
    b.respond(tid, "accept", "ok", th["proposal"]["rev"])                           # resolved at +60s, round 2
    clk.advance(seconds=100)
    a.handoff("AUTH", "done")                                                       # +160s
    clk.advance(seconds=5)
    ch.claim("DOCS")                                                                # started after handoff
    return c, tid


def test_report_numbers(scenario):
    c, tid = scenario
    s = summarize_events(c["alice"].events())
    assert s["intents"] == 2 and s["conflicts_detected"] == 1 and s["negotiations_opened"] == 1
    assert s["outcomes"] == {"accepted_after_counter": 1}
    assert s["rounds"]["per_negotiation"] == {tid: 2} and s["rounds"]["mean"] == 2.0
    assert s["time_to_resolution_s"]["per_negotiation"] == {tid: 50.0}
    assert s["claims"]["won"] == 3 and s["claims"]["lost_to_races"] == 1
    assert s["blocked"]["tasks"]["LOGIN"] == {"seconds": 160.0, "still_blocked": False}
    assert s["blocked"]["tasks"]["DOCS"]["seconds"] == 160.0
    assert s["handoffs"] == {"count": 1, "dependent_tasks": 2, "dependents_started_after_handoff": 1}
    assert s["threads_countered"] == 1
    assert s["retries"]["total_retries"] == 0 and s["retries"]["estimated_rejection_rate"] == 0.0
    assert s["flags"]["negotiations_that_hit_round_cap"] == []


def test_dependency_only_conflict_flagged(tmp_path):
    c = Cluster("memory", tmp_path, 3)
    a, b = c["alice"], c["bob"]
    a.create_task("A", "a"); b.create_task("B", "b", deps=["A"])
    a.claim("A"); b.claim("B")
    a.post_intent("A", ["src/a/*"])
    tid = b.post_intent("B", ["src/b/*"])["thread"]["id"]       # only a dependency link
    th = b.propose(tid, {"B": {"action": "defer", "until": "A"}}, "wait")
    a.respond(tid, "accept", "ok", th["proposal"]["rev"])
    s = summarize_events(a.events())
    assert s["flags"]["conflicts_that_only_needed_ordering"] == [tid]
    assert s["outcomes"] == {"accepted": 1}


def test_round_cap_and_contradiction_flags(tmp_path):
    c = Cluster("memory", tmp_path, 4)
    a, b, ch = c["alice"], c["bob"], c["chen"]
    for h, t in ((a, "A"), (b, "B"), (ch, "C")):
        h.create_task(t, t); h.claim(t)
    a.post_intent("A", ["src/x/*"])
    tid = b.post_intent("B", ["src/x/y.py"])["thread"]["id"]
    th = b.propose(tid, {"B": {"action": "keep"}}, "p")
    for who in (a, b, a):
        th = who.respond(tid, "reject", "no", th["proposal"]["rev"])
        if th["status"] != "open":
            break
        th = (b if who is a else a).propose(tid, {"x": {}}, "again")
    th = c["alice"].thread(tid)
    assert th["status"] == "escalated"
    c["alice"].resolve_human(tid, "alice first", "lead call")
    c.clock.advance(seconds=5)
    ch.post_intent("C", ["src/x/z.py"])       # later conflict touching resolved tasks => contradiction
    s = summarize_events(a.events())
    assert s["flags"]["negotiations_that_hit_round_cap"] == [tid]
    assert s["outcomes"]["human"] == 1
    assert [x["agreement_thread"] for x in s["flags"]["agreements_later_contradicted"]] == [tid]


def test_retry_attempts_recorded_from_events():
    evs = [{"id": str(i), "ts": f"2026-01-01T00:00:0{i}Z", "actor": "a", "kind": "x", "subject": "s",
            "data": {"attempt": n}} for i, n in enumerate([0, 2, 0, 1])]
    r = summarize_events(evs)["retries"]
    assert r == {"writes": 4, "writes_retried": 2, "total_retries": 3, "max_retries_one_write": 2,
                 "estimated_rejection_rate": round(3 / 7, 3)}


def test_markdown_and_cli_entrypoint(scenario, tmp_path, capsys):
    c, _ = scenario
    md = format_report_markdown(summarize_events(c["alice"].events()))
    assert "accepted_after_counter=1" in md and "lost to races" in md
    ev_dir = tmp_path / "wt" / "events" / "20260101"
    ev_dir.mkdir(parents=True)
    for e in c["alice"].events():
        (ev_dir / f"{e['ts']}-{e['id']}.json".replace(":", "")).write_text(json.dumps(e))
    assert build_report(tmp_path / "wt")["total_events"] == len(c["alice"].events())
    assert main(["--ledger-dir", str(tmp_path / "wt"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["negotiations_opened"] == 1


def test_empty_log():
    s = summarize_events([])
    assert s["total_events"] == 0 and s["rounds"]["mean"] is None
    assert "agent-ledger report" in format_report_markdown(s)
