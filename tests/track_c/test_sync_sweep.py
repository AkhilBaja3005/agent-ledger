"""C7: sync sweeps at most every 10 minutes; the stamp is local (inside .git), never in the ledger."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from conftest import git
from agent_ledger import ops
from agent_ledger.backend import GitBackend
from agent_ledger.core import Ledger


class Clock:
    def __init__(self):
        self.t = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


@pytest.fixture
def repo(world, monkeypatch):
    _, c = world
    lead = c["lead"]
    ops.init_repo(lead, handle="lead")
    clock = Clock()
    monkeypatch.setattr(GitBackend, "now", lambda self: clock())
    calls = []
    real = Ledger.sweep
    monkeypatch.setattr(Ledger, "sweep", lambda self: (calls.append(clock()), real(self))[1])
    return lead, clock, calls


def test_sweeps_first_time_then_throttles_then_again_after_10_min(repo):
    lead, clock, calls = repo
    assert ops.sync(lead)["sweep"]["swept"] is True and len(calls) == 1
    clock.advance(minutes=9, seconds=59)
    r = ops.sync(lead)
    assert r["sweep"]["swept"] is False and len(calls) == 1
    clock.advance(seconds=1)
    assert ops.sync(lead)["sweep"]["swept"] is True and len(calls) == 2
    ops.sync(lead)
    assert len(calls) == 2


def test_clock_moving_back_sweeps(repo):
    lead, clock, calls = repo
    clock.advance(hours=1)
    ops.sync(lead)
    clock.advance(hours=-1)
    ops.sync(lead)
    assert len(calls) == 2


def test_corrupt_stamp_means_sweep(repo):
    lead, clock, calls = repo
    ops.sync(lead)
    ops._sweep_stamp_path(lead).write_text("not json")
    ops.sync(lead)
    assert len(calls) == 2


def test_stamp_is_local_not_in_ledger(repo):
    lead, clock, calls = repo
    ops.sync(lead)
    p = ops._sweep_stamp_path(lead)
    assert p.is_file() and ".git" in str(p) and json.loads(p.read_text())["at"] > 0
    wt = GitBackend(lead).wt
    assert not list(wt.rglob("agent-ledger-sweep.json"))


def test_stalled_thread_escalates_through_sync_alone(world, monkeypatch):
    """Two members, overlapping intents, nobody runs anything but sync: thread escalates once the clock passes TTL."""
    _, c = world
    lead, bob = c["lead"], c["bob"]
    ops.init_repo(lead, handle="lead")
    ops.join_repo(bob, ops_invite(lead), handle="bob")
    clock = Clock()
    monkeypatch.setattr(GitBackend, "now", lambda self: clock())
    for r, tid in ((lead, "T1"), (bob, "T2")):
        ops.task_create(lead, tid, tid)
    ops.task_claim(lead, "T1")
    ops.task_claim(bob, "T2")
    ops.intent_post(bob, "T2", ["src/**"])
    th = ops.intent_post(lead, "T1", ["src/**"])["thread_id"]
    assert th
    ops.sync(lead)
    assert ops.thread_show(lead, th)["thread"]["status"] == "open"
    clock.advance(days=2)
    r = ops.sync(lead)
    assert th in r["sweep"]["escalated"]
    assert ops.thread_show(lead, th)["thread"]["status"] in ("escalated", "resolved")


def ops_invite(lead):
    from agent_ledger import membership as ms
    from agent_ledger.session import open_ledger
    be, _, actor = open_ledger(lead)
    return ms.create_invite(be, actor)[0]
