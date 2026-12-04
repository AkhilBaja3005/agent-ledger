import base64
import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from agent_ledger import membership as ms
from agent_ledger.backend import MemoryBackend, MemoryRemote
from agent_ledger.errors import *


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 4, tzinfo=timezone.utc)

    def __call__(self):
        return self.t


@pytest.fixture
def env():
    clk = Clock()
    r = MemoryRemote(clk)
    be = MemoryBackend(r)
    ms.init_ledger(be, email="lead@x.io", remote="/r.git", branch="agent-ledger")
    return be, clk, ms.Actor("lead")


def tamper(code, **kw):
    p = ms.decode_code(code)
    p.update(kw)
    return ms.encode_code(p)


def test_init_twice(env):
    be, _, _ = env
    with pytest.raises(AlreadyInitialized):
        ms.init_ledger(be, email="a@b.c", remote="r", branch="b")


def test_invite_join_roundtrip_and_single_use(env):
    be, _, lead = env
    code, rec = ms.create_invite(be, lead)
    assert "=" not in code
    m = ms.join_ledger(be, code, email="bob@x.io")
    assert m["handle"] == "bob" and m["invited_by"] == "lead"
    assert be.read("invites", rec["id"])["status"] == "accepted"
    with pytest.raises(InvalidInvite, match="already used"):
        ms.join_ledger(be, code, email="eve@x.io")


def test_forged_codes_generic(env):
    be, _, lead = env
    code, rec = ms.create_invite(be, lead, role="member")
    generic = InvalidInvite.GENERIC
    forged = [
        "garbage", "", base64.urlsafe_b64encode(b"{}").decode(),
        tamper(code, invite_id="inv-deadbeef"),            # unknown id
        tamper(code, ledger_id="L-00000000"),              # wrong ledger
        tamper(code, inviter="mallory"),                   # inviter mismatch
        tamper(code, role="lead"),                         # role escalation
        tamper(code, expires="2099-01-01T00:00:00Z"),      # expiry extension
        tamper(code, email="eve@x.io"),                    # email added
    ]
    for f in forged:
        with pytest.raises(InvalidInvite) as e:
            ms.join_ledger(be, f, email="eve@x.io")
        assert str(e.value) == generic, f
    assert be.read("invites", rec["id"])["status"] == "pending"
    assert be.read("members", "eve") is None


def test_expiry_revoke_email(env):
    be, clk, lead = env
    code, rec = ms.create_invite(be, lead, ttl=timedelta(hours=1))
    clk.t += timedelta(hours=2)
    with pytest.raises(InvalidInvite, match="expired"):
        ms.join_ledger(be, code, email="b@x.io")
    assert ms.list_invites(be)[0]["status"] == "expired"
    clk.t -= timedelta(hours=2)
    c2, r2 = ms.create_invite(be, lead, email="only@x.io")
    with pytest.raises(InvalidInvite, match="different email"):
        ms.join_ledger(be, c2, email="other@x.io")
    ms.join_ledger(be, c2, email="ONLY@x.io")
    c3, r3 = ms.create_invite(be, lead)
    ms.revoke_invite(be, lead, r3["id"])
    with pytest.raises(InvalidInvite, match="revoked"):
        ms.join_ledger(be, c3, email="z@x.io")
    with pytest.raises(PermissionDenied):
        ms.revoke_invite(be, lead, r3["id"])  # not pending


def test_policy_and_roles(env):
    be, _, lead = env
    code, _ = ms.create_invite(be, lead)
    ms.join_ledger(be, code, email="bob@x.io")
    bob = ms.Actor("bob")
    with pytest.raises(PermissionDenied):
        ms.create_invite(be, bob, role="lead")
    c, rec = ms.create_invite(be, bob)  # members policy: fine
    ms.revoke_invite(be, lead, rec["id"])  # lead may revoke a member's invite
    with pytest.raises(PermissionDenied):
        ms.revoke_invite(be, bob, c and ms.create_invite(be, lead)[1]["id"])  # bob cannot revoke lead's
    be2 = MemoryBackend()
    ms.init_ledger(be2, email="l@x.io", remote="r", branch="b", invite_policy="lead")
    c, _ = ms.create_invite(be2, ms.Actor("l"))
    ms.join_ledger(be2, c, email="m@x.io")
    with pytest.raises(PermissionDenied):
        ms.create_invite(be2, ms.Actor("m"))
    with pytest.raises(NotMember):
        ms.create_invite(be2, ms.Actor("ghost"))


def test_handle_collision(env):
    be, _, lead = env
    c, _ = ms.create_invite(be, lead)
    with pytest.raises(HandleTaken):
        ms.join_ledger(be, c, email="lead@other.io")
    assert be.list("invites")[0]["status"] == "pending"  # not consumed
    ms.join_ledger(be, c, email="lead@other.io", handle="lead2")


def test_race_single_use():
    r = MemoryRemote()
    be = MemoryBackend(r)
    ms.init_ledger(be, email="lead@x.io", remote="r", branch="b")
    code, _ = ms.create_invite(be, ms.Actor("lead"))
    res = []

    def go(i):
        try:
            res.append(ms.join_ledger(MemoryBackend(r), code, email=f"u{i}@x.io")["handle"])
        except InvalidInvite as e:
            res.append(None)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len([x for x in res if x]) == 1
    assert len(be.list("members")) == 2


def test_leave_releases_and_lastlead(env):
    be, _, lead = env
    c, _ = ms.create_invite(be, lead)
    ms.join_ledger(be, c, email="bob@x.io")
    be.transact("seed", lambda tx: (
        tx.put("tasks", "T-1", {"id": "T-1", "status": "claimed", "claim": {"owner": "bob"}, "deps": []}),
        tx.put("tasks", "T-2", {"id": "T-2", "status": "claimed", "claim": {"owner": "lead"}, "deps": []}),
        tx.put("intents", "I-1", {"id": "I-1", "owner": "bob", "status": "active"})))
    r = ms.leave_ledger(be, ms.Actor("bob"))
    assert r["released_tasks"] == ["T-1"] and r["withdrawn_intents"] == ["I-1"]
    assert be.read("tasks", "T-1")["status"] == "open" and be.read("tasks", "T-2")["status"] == "claimed"
    assert be.read("members", "bob") is None
    with pytest.raises(PermissionDenied):
        ms.leave_ledger(be, lead)
    with pytest.raises(NotMember):
        ms.leave_ledger(be, ms.Actor("bob"))


def test_status_and_actor(env):
    be, _, lead = env
    assert ms.resolve_actor(be, "LEAD@x.io").handle == "lead"
    with pytest.raises(NotMember):
        ms.resolve_actor(be, "nobody@x.io")
    s = ms.ledger_status(be, lead)
    assert s["you"] == "lead" and s["tasks"]["total"] == 0
    with pytest.raises(NotInitialized):
        ms.ledger_status(MemoryBackend(), None)
