"""C6: Ledger.transfer_lead on both backends, plus CLI `lead transfer` and the event contract."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_ledger.errors import AuthorityError, InvalidStateError, NotFoundError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from check_events import check_event  # noqa: E402


def escalated_thread(c):
    a, b, ch = c["alice"], c["bob"], c["chen"]
    a.create_task("A", "a"); b.create_task("B", "b")
    a.claim("A"); b.claim("B")
    a.post_intent("A", ["src/x/*"])
    tid = b.post_intent("B", ["src/x/y.py"])["thread"]["id"]
    b.escalate(tid, "need a human")
    return tid


def test_lead_transfers_roles_and_settings(make):
    c = make(3)
    a, b = c["alice"], c["bob"]
    r = a.transfer_lead("bob")
    assert r == {"from": "alice", "to": "bob", "retargeted": []}
    tx = a.b.read_tx()
    assert a.settings(tx)["lead"] == "bob"
    assert tx.get("members", "alice")["role"] == "member" and tx.get("members", "bob")["role"] == "lead"
    b.configure(thread_ttl_s=1800)  # the new lead can use lead-gated writes; the settings object is consistent
    assert b.settings(b.b.read_tx())["lead"] == "bob"


def test_only_current_lead_may_transfer(make):
    c = make(3)
    with pytest.raises(AuthorityError):
        c["bob"].transfer_lead("chen")
    c["alice"].transfer_lead("bob")
    with pytest.raises(AuthorityError):  # alice is no longer lead
        c["alice"].transfer_lead("chen")
    assert c["bob"].transfer_lead("chen")["to"] == "chen"


def test_new_lead_must_be_member_and_different(make):
    c = make(3)
    with pytest.raises(NotFoundError):
        c["alice"].transfer_lead("nobody")
    with pytest.raises(InvalidStateError):
        c["alice"].transfer_lead("alice")
    assert c["alice"].b.read_tx().get("members", "alice")["role"] == "lead"  # nothing changed


def test_escalated_threads_retarget_and_new_lead_resolves(make):
    c = make(3)
    tid = escalated_thread(c)
    assert c["alice"].thread(tid)["escalated_to"] == ["alice"]
    r = c["alice"].transfer_lead("chen")
    assert r["retargeted"] == [tid]
    assert c["alice"].thread(tid)["escalated_to"] == ["chen"]
    with pytest.raises(AuthorityError):
        c["alice"].resolve_human(tid, "x", "old lead no longer allowed")
    assert c["chen"].resolve_human(tid, "defer B", "new lead decides")["thread"] == tid


def test_open_threads_untouched_and_event_matches_contract(make):
    c = make(3)
    a, b = c["alice"], c["bob"]
    a.create_task("A", "a"); b.create_task("B", "b")
    a.claim("A"); b.claim("B")
    a.post_intent("A", ["src/x/*"])
    tid = b.post_intent("B", ["src/x/y.py"])["thread"]["id"]
    a.transfer_lead("bob")
    assert a.thread(tid)["status"] == "open"
    ev = [e for e in a.events() if e["kind"] == "lead_transferred"]
    assert len(ev) == 1 and ev[0]["actor"] == "alice"
    assert check_event(ev[0]) == [] and ev[0]["data"]["to"] == "bob"


VENV = str(Path(sys.executable).parent)
ENV = {**os.environ, "PATH": os.pathsep.join([VENV, "/usr/bin", "/bin"])}


def cli(repo, *args, ok=True):
    r = subprocess.run(["agent-ledger", *args, "-C", str(repo), "--json"], capture_output=True, text=True, env=ENV)
    assert (r.returncode == 0) == ok, (args, r.stdout, r.stderr)
    return json.loads(r.stdout)


def test_cli_lead_transfer(world):
    _, c = world
    lead, bob = c["lead"], c["bob"]
    cli(lead, "init", "--handle", "lead")
    cli(bob, "join", cli(lead, "invite")["code"])
    err = cli(bob, "lead", "transfer", "bob", ok=False)
    assert err["error"]["code"] == "authority"
    assert cli(lead, "lead", "transfer", "ghost", ok=False)["error"]["code"] == "not_found"
    r = cli(lead, "lead", "transfer", "bob")
    assert r["lead"]["from"] == "lead" and r["lead"]["to"] == "bob"
    st = cli(bob, "status")["status"]
    assert st["settings"]["lead"] == "bob"
    assert {m["handle"]: m["role"] for m in st["members"]} == {"lead": "member", "bob": "lead"}
    assert cli(lead, "lead", "transfer", "lead", ok=False)["error"]["code"] == "authority"
