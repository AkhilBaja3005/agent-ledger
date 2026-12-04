"""Backend-swap tests: identical negotiation suite on MemoryBackend and GitBackend."""
from __future__ import annotations

import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agent_ledger import GitBackend, Ledger, MemoryBackend, MemoryStore
from agent_ledger.errors import AuthorityError, InvalidStateError, StaleStateError

NAMES = ["alice", "bob", "chen", "dana"]


class _Clock:
    def __init__(self) -> None:
        self.t = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.t

    def advance(self, **kw: int) -> None:
        self.t += timedelta(**kw)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


class _SwapCluster:
    def __init__(self, kind: str, tmp_path: Path, n: int) -> None:
        self.clock = _Clock()
        self.kind = kind
        self.ledgers: dict[str, Ledger] = {}
        if kind == "git":
            bare = tmp_path / "remote.git"
            _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
            seed = tmp_path / "_seed"
            _git(tmp_path, "clone", "-q", str(bare), str(seed))
            _git(seed, "config", "user.name", "seed")
            _git(seed, "config", "user.email", "seed@example.com")
            (seed / "README.md").write_text("# seed\n", encoding="utf-8")
            _git(seed, "add", "README.md")
            _git(seed, "commit", "-qm", "init")
            _git(seed, "push", "-q", "origin", "main")
        else:
            store = MemoryStore(self.clock)

        for i, h in enumerate(NAMES[:n]):
            if kind == "git":
                repo = tmp_path / h
                _git(tmp_path, "clone", "-q", str(bare), str(repo))
                _git(repo, "config", "user.name", h)
                _git(repo, "config", "user.email", f"{h}@example.com")
                be = GitBackend(repo, clock=self.clock, seed=i)
                if i == 0:
                    be.create_branch()
                else:
                    be.attach()
            else:
                be = MemoryBackend(store)
            self.ledgers[h] = Ledger(be, h)
            self.ledgers[h].add_member(email=f"{h}@example.com", role="lead" if h == "alice" else "member")
        self.ledgers["alice"].configure(lead="alice")

    def __getitem__(self, h: str) -> Ledger:
        return self.ledgers[h]


@pytest.fixture(params=["memory", "git"])
def swap_cluster(request, tmp_path: Path):
    def _make(n: int = 4) -> _SwapCluster:
        return _SwapCluster(request.param, tmp_path, n)
    return _make


def _setup_overlap(c: _SwapCluster) -> str:
    c["alice"].create_task("AUTH", "auth")
    c["bob"].create_task("LOGIN", "login", deps=["AUTH"])
    c["alice"].claim("AUTH")
    c["bob"].claim("LOGIN")
    c["alice"].post_intent("AUTH", ["src/auth/*"])
    res = c["bob"].post_intent("LOGIN", ["src/auth/login.py"])
    assert res["thread"] and res["conflicts"]
    return res["thread"]["id"]


def test_swap_two_party_accept_and_handoff(swap_cluster) -> None:
    c = swap_cluster(2)
    tid = _setup_overlap(c)
    th = c["bob"].propose(tid, {"LOGIN": {"action": "defer", "until": "AUTH"}}, "bob waits")
    done = c["alice"].respond(tid, "accept", "ok", th["proposal"]["rev"])
    assert done["status"] == "resolved"
    assert c["alice"].decisions()[0]["outcome"] == "accepted"
    res = c["alice"].handoff("AUTH", "auth done", contracts=["POST /login"])
    assert c["bob"].get_handoff("AUTH")["contracts"] == ["POST /login"]
    assert res["unblocked"] == []


def test_swap_three_party_counter_and_accept(swap_cluster) -> None:
    c = swap_cluster(4)
    for h, t in (("bob", "B"), ("chen", "C"), ("dana", "D")):
        c[h].create_task(t, t)
        c[h].claim(t)
    c["bob"].post_intent("B", ["src/mod/*"])
    c["chen"].post_intent("C", ["src/mod/x.py"])
    tid = c["dana"].post_intent("D", ["src/mod/y.py"])["thread"]["id"]

    th = c["bob"].propose(tid, {"C": {"action": "defer", "until": "B"}}, "serial")
    th = c["chen"].respond(tid, "accept", "ok", th["proposal"]["rev"])
    assert th["status"] == "open"
    th = c["dana"].respond(tid, "counter", "split", th["proposal"]["rev"], plan={"D": {"action": "keep"}})
    assert th["round"] == 2
    for h in ("bob", "chen"):
        th = c[h].respond(tid, "accept", "ok", th["proposal"]["rev"])
    assert th["status"] == "resolved"


def test_swap_round_cap_escalation_and_resolve(swap_cluster) -> None:
    c = swap_cluster(3)
    tid = _setup_overlap(c)
    th = c["bob"].propose(tid, {"LOGIN": {"action": "keep"}}, "r1")
    for i in range(3):
        who = "alice" if i % 2 == 0 else "bob"
        th = c[who].respond(tid, "reject", "no", th["proposal"]["rev"])
        if th["status"] == "open" and not th["proposal"]:
            th = c["bob" if who == "alice" else "alice"].propose(tid, {"AUTH": {"action": "keep"}}, "again")
    assert th["status"] == "escalated"
    with pytest.raises(AuthorityError):
        c["bob"].resolve_human(tid, "bob-wins", "no")
    dec = c["alice"].resolve_human(tid, "alice-first", "lead decision")
    assert dec["decided_by_human"] is True
    assert c["alice"].thread(tid)["status"] == "resolved"


def test_swap_stale_state_aborts(swap_cluster) -> None:
    c = swap_cluster(2)
    tid = _setup_overlap(c)
    th = c["bob"].propose(tid, {"LOGIN": {"action": "keep"}}, "v1")
    old_rev = th["proposal"]["rev"]
    c["alice"].respond(tid, "counter", "v2", old_rev, plan={"AUTH": {"action": "keep"}})
    with pytest.raises(StaleStateError):
        c["bob"].respond(tid, "accept", "late", old_rev)


def test_swap_tiebreak_deterministic(swap_cluster) -> None:
    c = swap_cluster(2)
    c["bob"].create_task("B", "b")
    c["alice"].create_task("A", "a")
    c["bob"].claim("B")
    c.clock.advance(seconds=5)
    c["alice"].claim("A")
    c["bob"].post_intent("B", ["src/*"])
    tid = c["alice"].post_intent("A", ["src/*"])["thread"]["id"]
    c["alice"].escalate(tid, "stuck")
    with pytest.raises(InvalidStateError):
        c["alice"].tiebreak(tid)
    c.clock.advance(seconds=3601)
    dec = c["alice"].tiebreak(tid)
    assert dec["outcome"] == "tie-break"
    assert "bob wins B" in dec["rationale"]
