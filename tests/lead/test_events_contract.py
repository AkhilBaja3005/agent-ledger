"""Every event the core can write must satisfy docs/EVENTS.md (scripts/check_events.py)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from check_events import check_event  # noqa: E402
from tests.core_cluster import Cluster  # noqa: E402


def test_all_core_events_match_contract(tmp_path):
    c = Cluster("memory", tmp_path, 3)
    a, b, ch = c["alice"], c["bob"], c["chen"]
    a.create_task("A", "a"); b.create_task("B", "b", deps=["A"]); ch.create_task("C", "c")
    a.claim("A"); b.claim("B")
    with pytest.raises(Exception):
        ch.claim("A")                                    # claim_lost
    a.claim("A")                                         # claim_renewed
    a.post_intent("A", ["src/x/*"])
    tid = b.post_intent("B", ["src/x/y.py"])["thread"]["id"]
    th = b.propose(tid, {"B": {"action": "keep"}}, "p")
    th = a.respond(tid, "counter", "c", th["proposal"]["rev"], plan={"B": {"action": "defer", "until": "A"}})
    b.respond(tid, "accept", "ok", th["proposal"]["rev"])
    a.handoff("A", "done")
    b.release("B")
    c.clock.advance(seconds=99999)
    a.sweep()                                            # sweep (+ claim_expired if any)
    ch.leave()
    kinds = set()
    for e in a.events():
        assert check_event(e) == [], (e["kind"], check_event(e))
        kinds.add(e["kind"])
    assert {"claim", "claim_lost", "claim_renewed", "intent", "conflict", "negotiation_opened", "propose",
            "counter", "accept", "resolved", "handoff", "release", "sweep", "leave", "task_created"} <= kinds


def test_validator_rejects_bad_events():
    good = {"id": "x", "ts": "2026-01-01T00:00:00.000Z", "actor": "a", "kind": "claim", "subject": "T",
            "data": {"attempt": 0}}
    assert check_event(good) == []
    assert check_event({**good, "kind": "nope"}) != []
    assert check_event({**good, "ts": "yesterday"}) != []
    assert check_event({**good, "kind": "handoff"}) != []          # missing data.unblocked
    assert check_event({**good, "data": {}}) != []                 # missing attempt
