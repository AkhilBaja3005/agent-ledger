import threading

import pytest

from agent_ledger.errors import (AuthorityError, ClaimLost, InvalidStateError, StaleStateError)


def run_all(fns):
    out, errs = [None] * len(fns), [None] * len(fns)

    def w(i, f):
        try:
            out[i] = f()
        except Exception as e:  # noqa
            errs[i] = e
    ts = [threading.Thread(target=w, args=(i, f)) for i, f in enumerate(fns)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out, errs


def plan(**kw):
    return {k: v for k, v in kw.items()}


# ---------------------------------------------------------------- claims
def test_same_task_exactly_one_winner(make):
    c = make(6)
    c["alice"].create_task("T1", "x")
    hs = list(c.ledgers)
    out, errs = run_all([lambda h=h: c[h].claim("T1") for h in hs])
    assert sum(e is None for e in errs) == 1
    assert all(isinstance(e, ClaimLost) for e in errs if e)
    assert c["alice"].board()["tasks"][0]["claim"]["owner"] in hs


def test_distinct_claims_all_succeed(make):
    c = make(6)
    hs = list(c.ledgers)
    for h in hs:
        c["alice"].create_task(f"T-{h}", h)
    out, errs = run_all([lambda h=h: c[h].claim(f"T-{h}") for h in hs])
    assert errs == [None] * 6
    assert {t["claim"]["owner"] for t in c["alice"].board()["tasks"]} == set(hs)


def test_claim_expiry_releases(make):
    c = make(2)
    c["alice"].create_task("T1", "x")
    c["bob"].claim("T1", ttl_s=60)
    with pytest.raises(ClaimLost):
        c["alice"].claim("T1")
    c.clock.advance(seconds=61)
    c["alice"].claim("T1")


def test_leave_releases(make):
    c = make(2)
    c["alice"].create_task("T1", "x")
    c["bob"].claim("T1")
    assert c["bob"].leave() == ["T1"]
    c["alice"].claim("T1")


def test_cannot_act_for_others(make):
    c = make(3)
    c["alice"].create_task("T1", "x")
    c["bob"].claim("T1")
    with pytest.raises(AuthorityError):
        c["chen"].release("T1")
    with pytest.raises(AuthorityError):
        c["chen"].handoff("T1", "s")
    with pytest.raises(AuthorityError):
        c["chen"].post_intent("T1", ["a/*"])


def test_push_storm_events_all_present(make):
    c = make(6)
    per = 5
    hs = list(c.ledgers)
    before = len(c["alice"].events())

    def emit(h):
        for i in range(per):
            c.backends[h].transact("e", lambda tx, i=i: tx.emit(h, "storm", f"{h}-{i}"))
    _, errs = run_all([lambda h=h: emit(h) for h in hs])
    assert errs == [None] * 6
    ev = [e for e in c["alice"].events() if e["kind"] == "storm"]
    assert len(ev) == 6 * per and len({e["subject"] for e in ev}) == 6 * per
    assert len(c["alice"].events()) >= before + 6 * per


# ---------------------------------------------------------------- negotiation
def setup_overlap(c, a="alice", b="bob"):
    c[a].create_task("AUTH", "auth")
    c[b].create_task("LOGIN", "login", deps=["AUTH"])
    c[a].claim("AUTH"); c[b].claim("LOGIN")
    c[a].post_intent("AUTH", ["src/auth/*"])
    r = c[b].post_intent("LOGIN", ["src/auth/login.py"])
    assert r["thread"] and r["conflicts"]
    return r["thread"]["id"]


def test_two_party_accept_decision_handoff_unblocks(make):
    c = make(2)
    tid = setup_overlap(c)
    th = c["bob"].propose(tid, {"LOGIN": {"action": "defer", "until": "AUTH"}}, "bob waits for alice")
    assert th["status"] == "open"
    th = c["alice"].respond(tid, "accept", "ok", th["proposal"]["rev"])
    assert th["status"] == "resolved"
    d = c["alice"].decisions()
    assert len(d) == 1 and d[0]["outcome"] == "accepted" and d[0]["thread"] == tid
    assert all(p["agreed"] for p in d[0]["participants"])
    assert "LOGIN" in c["alice"].board()["tasks"][1]["id"]
    res = c["alice"].handoff("AUTH", "done", contracts=["POST /login"])
    assert c["bob"].get_handoff("AUTH")["contracts"] == ["POST /login"]
    assert res["unblocked"] == []  # LOGIN is claimed, not open: not 'newly ready'
    assert [t for t in c["bob"].board()["tasks"] if t["id"] == "LOGIN"][0]["blocked_by"] == []


def test_handoff_unblocks_open_dependent(make):
    c = make(2)
    c["alice"].create_task("A", "a"); c["alice"].create_task("B", "b", deps=["A"])
    assert c["bob"].board()["ready"] == ["A"]
    c["alice"].claim("A")
    assert c["alice"].handoff("A", "done")["unblocked"] == ["B"]
    assert c["bob"].board()["ready"] == ["B"]


def test_three_party_all_must_accept_counter_restarts(make):
    c = make(4)
    for h, t in (("bob", "B"), ("chen", "C"), ("dana", "D")):
        c[h].create_task(t, t); c[h].claim(t)
    c["bob"].post_intent("B", ["src/mod/*"])
    c["chen"].post_intent("C", ["src/mod/x.py"])
    r = c["dana"].post_intent("D", ["src/mod/y.py"])
    tid = r["thread"]["id"]
    assert set(r["thread"]["participants"]) == {"bob", "chen", "dana"}
    th = c["bob"].propose(tid, {"C": {"action": "defer", "until": "B"}}, "serial")
    th = c["chen"].respond(tid, "accept", "ok", th["proposal"]["rev"])
    assert th["status"] == "open"  # dana has not accepted
    th = c["dana"].respond(tid, "counter", "split by file", th["proposal"]["rev"],
                           plan={"D": {"action": "keep"}})
    assert th["round"] == 2 and th["proposal"]["author"] == "dana"
    assert th["proposal"]["accepts"] == ["dana"]
    for h in ("bob", "chen"):
        th = c[h].respond(tid, "accept", "ok", th["proposal"]["rev"])
    assert th["status"] == "resolved" and th["round"] == 2


def test_round_cap_escalates_to_lead_then_human_resolves(make):
    c = make(3)
    tid = setup_overlap(c)
    th = c["bob"].propose(tid, {"LOGIN": {"action": "keep"}}, "mine")
    for i in range(3):
        who = "alice" if i % 2 == 0 else "bob"
        th = c[who].respond(tid, "reject", "no", th["proposal"]["rev"]) if th["proposal"] else th
        if th["status"] == "open" and not th["proposal"]:
            th = c["bob" if who == "alice" else "alice"].propose(tid, {"x": {}}, "again")
    assert th["status"] == "escalated" and th["escalated_to"] == ["alice"]
    with pytest.raises(AuthorityError):
        c["bob"].resolve_human(tid, "mine", "no")
    rec = c["alice"].resolve_human(tid, "alice-first", "lead call")
    assert rec["decided_by_human"] and c["alice"].thread(tid)["status"] == "resolved"


def test_tiebreak_earliest_claim_then_handle(make):
    c = make(2)
    c["bob"].create_task("B", "b"); c["alice"].create_task("A", "a")
    c["bob"].claim("B")
    c.clock.advance(seconds=5)
    c["alice"].claim("A")
    c["bob"].post_intent("B", ["src/*"])
    tid = c["alice"].post_intent("A", ["src/*"])["thread"]["id"]
    c["alice"].escalate(tid, "stuck")
    with pytest.raises(InvalidStateError):
        c["alice"].tiebreak(tid)  # humans still have time
    c.clock.advance(seconds=3601)
    rec = c["alice"].tiebreak(tid)
    assert rec["outcome"] == "tie-break" and "bob wins B" in rec["rationale"]
    assert c["alice"].board()["tasks"][0]["deps"] == ["B"]  # A deferred behind B


def test_tiebreak_equal_timestamp_lowest_handle(make):
    c = make(2)
    c["bob"].create_task("B", "b"); c["alice"].create_task("A", "a")
    c["bob"].claim("B"); c["alice"].claim("A")  # same fake-clock instant
    c["bob"].post_intent("B", ["src/*"])
    tid = c["alice"].post_intent("A", ["src/*"])["thread"]["id"]
    c["alice"].escalate(tid, "stuck")
    assert "alice wins A" in c["alice"].tiebreak(tid, force=True)["rationale"]


def test_scope_change_never_auto_accepted(make):
    c = make(2)
    tid = setup_overlap(c)
    th = c["bob"].propose(tid, {"AUTH": {"action": "keep"}}, "change public API", flags={"interface_change": True})
    assert th["status"] == "escalated" and th["proposal"] is None
    assert c["alice"].decisions() == []


def test_stale_accept_aborts(make):
    c = make(3)
    tid = setup_overlap(c)
    th = c["bob"].propose(tid, {"LOGIN": {"action": "keep"}}, "v1")
    old = th["proposal"]["rev"]
    c["alice"].respond(tid, "counter", "v2", old, plan={"AUTH": {"action": "keep"}})
    with pytest.raises(StaleStateError):
        c["bob"].respond(tid, "accept", "late", old)


def test_non_participant_cannot_respond(make):
    c = make(3)
    tid = setup_overlap(c)
    th = c["bob"].propose(tid, {"LOGIN": {"action": "keep"}}, "p")
    with pytest.raises(AuthorityError):
        c["chen"].respond(tid, "accept", "hi", th["proposal"]["rev"])


def test_offline_member_escalates_not_hangs_and_rejoins(make):
    c = make(3)
    c["chen"].create_task("F", "f")
    c["chen"].claim("F", ttl_s=600)
    c["chen"].post_intent("F", ["src/ci/*"], ttl_s=600)
    c["bob"].create_task("B", "b"); c["bob"].claim("B")
    tid = c["bob"].post_intent("B", ["src/ci/*"])["thread"]["id"]
    c.clock.advance(seconds=700)  # chen offline: claim + intent expired
    res = c["alice"].sweep()
    assert "F" in res["released"] and tid in res["escalated"]
    assert c["alice"].thread(tid)["status"] == "escalated"
    c["chen"].claim("F")  # rejoin and catch up
    assert [t for t in c["chen"].board()["tasks"] if t["id"] == "F"][0]["claim"]["owner"] == "chen"


def test_chain_handoffs_in_order(make):
    c = make(5)
    c["chen"].create_task("C", "c"); c["dana"].create_task("D", "d", deps=["C"]); c["eli"].create_task("E", "e", deps=["D"])
    assert c["eli"].board()["ready"] == ["C"]
    c["chen"].claim("C"); assert c["chen"].handoff("C", "x")["unblocked"] == ["D"]
    c["dana"].claim("D"); assert c["dana"].handoff("D", "x")["unblocked"] == ["E"]


def test_decision_and_handoff_are_plain_text(make):
    c = make(2)
    tid = setup_overlap(c)
    th = c["bob"].propose(tid, {"LOGIN": {"action": "keep"}}, "why not")
    c["alice"].respond(tid, "accept", "fine", th["proposal"]["rev"])
    did = c["alice"].decisions()[0]["id"]
    txt = c["alice"].b.read_tx().get_text(f"decisions/{did}.md")
    assert "Rationale" in txt and "alice" in txt and "bob" in txt
