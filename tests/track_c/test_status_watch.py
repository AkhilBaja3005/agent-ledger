"""C6: status one-screen snapshot, stable JSON keys, watch prints only changes."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from agent_ledger import ops

VENV = str(Path(sys.executable).parent)
ENV = {**os.environ, "PATH": os.pathsep.join([VENV, "/usr/bin", "/bin"])}

FIXED = {
    "ledger_id": "L-test", "branch": "agent-ledger", "you": "lead", "settings": {"enforcement": "warn"},
    "members": [{"handle": "bob", "role": "member", "holds": ["T3"]}, {"handle": "lead", "role": "lead", "holds": []}],
    "holds": [{"task": "T3", "owner": "bob", "title": "bob work", "expires": None}],
    "threads": [{"id": "thr-1", "status": "open", "age_s": 125, "participants": ["bob", "lead"], "tasks": ["T1", "T3"],
                 "round": 1}],
    "escalations": [{"id": "thr-2", "status": "escalated", "age_s": 90000, "participants": ["bob", "eve"],
                     "tasks": ["T4"], "round": 3}],
    "unblocked": ["T5", "T6"],
    "invites_pending": [{"id": "inv-1", "role": "member", "inviter": "lead", "expires": "2026-12-11T00:00:00.000Z"}],
}

SNAPSHOT = """\
L-test [agent-ledger]  you: lead  enforcement: warn
Members: bob[member], lead[lead]

MEMBERS (2)
  bob            member  holds: T3
  lead           lead    holds: -

HELD (1)
  T3             bob          bob work

OPEN THREADS (1)
  thr-1  age 2m  r1  bob,lead  tasks T1,T3

ESCALATIONS (1)
  thr-2  age 1d  bob,eve  tasks T4

UNBLOCKED TASKS: T5, T6
PENDING INVITES (1)
  inv-1  member  by lead  expires 2026-12-11T00:00:00.000Z"""


def test_render_snapshot():
    assert ops.render_status(FIXED) == SNAPSHOT


def test_render_empty():
    s = {**FIXED, "holds": [], "threads": [], "escalations": [], "unblocked": [], "invites_pending": []}
    out = ops.render_status(s)
    assert "UNBLOCKED TASKS: none" in out and out.count("  none") == 3


def test_diff_only_changes():
    a = {"task T1": "open", "claim T1": "held by bob", "member bob": "member"}
    assert ops.diff_snapshots(a, dict(a)) == []
    b = {"task T1": "done", "member bob": "member", "thread x": "open r1 a,b"}
    d = ops.diff_snapshots(a, b)
    assert [ops.format_change(c) for c in d] == ["- claim T1 (was held by bob)", "~ task T1: open -> done",
                                                 "+ thread x: open r1 a,b"]


def cli(repo, *args):
    r = subprocess.run(["agent-ledger", *args, "-C", str(repo), "--json"], capture_output=True, text=True, env=ENV)
    assert r.returncode == 0, (args, r.stdout, r.stderr)
    return json.loads(r.stdout)


def test_status_json_keys_stable(world):
    _, c = world
    cli(c["lead"], "init")
    code = cli(c["lead"], "invite")["code"]
    cli(c["bob"], "join", code)
    cli(c["lead"], "invite")  # one pending invite
    cli(c["lead"], "task", "create", "--id", "T1", "--title", "one")
    cli(c["lead"], "task", "create", "--id", "T2", "--title", "two", "--deps", "T1")
    cli(c["bob"], "task", "claim", "T1")
    s = cli(c["lead"], "status")["status"]
    assert set(s) >= {"ledger_id", "remote", "branch", "settings", "you", "members", "tasks", "my_claims",
                      "active_intents", "open_threads", "escalated_threads", "pending_invites",  # v1 keys kept
                      "holds", "threads", "escalations", "unblocked", "invites_pending", "now"}
    assert [h["task"] for h in s["holds"]] == ["T1"] and s["holds"][0]["owner"] == "bob"
    assert [m["holds"] for m in s["members"] if m["handle"] == "bob"] == [["T1"]]
    assert len(s["invites_pending"]) == 1
    out = subprocess.run(["agent-ledger", "status", "-C", str(c["lead"])], capture_output=True, text=True, env=ENV).stdout
    assert "HELD (1)" in out and "bob" in out


def test_watch_prints_only_changes(world):
    _, c = world
    cli(c["lead"], "init")
    code = cli(c["lead"], "invite")["code"]
    cli(c["bob"], "join", code)
    cli(c["lead"], "task", "create", "--id", "T1", "--title", "one")
    p = subprocess.Popen(["agent-ledger", "watch", "--interval", "3", "--count", "5", "--json", "-C", str(c["lead"])],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=ENV)
    first = p.stdout.readline()  # blocks until the baseline poll is done (no timing guess; CI runners are slow)
    cli(c["bob"], "task", "claim", "T1")
    out, err = p.communicate(timeout=120)
    lines = [json.loads(x) for x in (first + out).splitlines()]
    assert lines[0]["event"] == "start"
    changes = lines[1:]
    keys = [(x["change"], x["key"]) for x in changes]
    assert ("added", "claim T1") in keys and ("changed", "task T1") in keys
    assert len(keys) == len(set(keys))  # each change reported once, not on every poll
