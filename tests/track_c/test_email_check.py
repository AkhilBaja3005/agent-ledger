"""C4: setup and doctor flag missing / shared-looking / duplicate git user.email."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_ledger.doctor import email_problem
from conftest import git

VENV = str(Path(sys.executable).parent)
ENV = {**os.environ, "PATH": os.pathsep.join([VENV, "/usr/bin", "/bin"])}


def cli(repo, *args, ok=True):
    r = subprocess.run(["agent-ledger", *args, "-C", str(repo), "--json"], capture_output=True, text=True, env=ENV)
    assert (r.returncode == 0) == ok, (args, r.stdout, r.stderr)
    return json.loads(r.stdout)


@pytest.mark.parametrize("email", ["ci-noreply@corp.io", "me@example.com",
                                   "Admin@corp.io", "root@host.local"])
def test_shared_unit(email):
    p = email_problem(email)
    assert p and p[0] == "shared" and "git config user.email" in p[2]


def test_ok_and_missing_unit():
    assert email_problem("12345+dev@users.noreply.github.com") is None
    assert email_problem("alice@corp.io") is None
    assert email_problem("lead@x.io") is None
    assert email_problem("administrator@corp.io") is None
    p = email_problem("")
    assert p and p[0] == "missing"


def test_doctor_flags_shared(world):
    _, c = world
    lead = c["lead"]
    cli(lead, "init", "--handle", "lead")
    git(lead, "config", "user.email", "noreply@example.com")
    r = subprocess.run(["agent-ledger", "doctor", "-C", str(lead), "--json"], capture_output=True, text=True, env=ENV)
    checks = {k["name"]: k for k in json.loads(r.stdout)["checks"]} if r.stdout.startswith("{") else {}
    assert checks["email"]["status"] == "warn" and "git config user.email" in checks["email"]["fix"]


def test_doctor_flags_duplicate(world):
    """CLI join refuses a second member with the same email, so plant one the way a hand edit would."""
    _, c = world
    lead = c["lead"]
    cli(lead, "init", "--handle", "lead")
    from agent_ledger.backend import GitBackend
    be = GitBackend(lead)
    be.attach()
    be.transact("plant dup", lambda tx: tx.put("members", "lead2", {
        "handle": "lead2", "email": "lead@x.io", "tool": "x", "role": "member", "invited_by": "lead",
        "joined": "2026-01-01T00:00:00Z"}))
    doc = subprocess.run(["agent-ledger", "doctor", "-C", str(lead), "--json"], capture_output=True, text=True, env=ENV)
    dup = [k for k in json.loads(doc.stdout)["checks"] if k["name"] == "email" and k["status"] == "fail"]
    assert dup and "lead2" in dup[0]["detail"] and "lead" in dup[0]["detail"]


def test_setup_flags_shared_email(world):
    _, c = world
    lead = c["lead"]
    git(lead, "config", "user.email", "admin@corp.io")
    r = cli(lead, "setup", "--yes")
    em = [a for a in r["actions"] if a["name"] == "email"][0]
    assert em["status"] == "warn" and "git config user.email" in em["detail"]


def test_setup_missing_email(world, tmp_path):
    _, c = world
    lead = c["lead"]
    git(lead, "config", "--unset", "user.email")
    env = {**ENV, "HOME": str(tmp_path / "emptyhome"), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    (tmp_path / "emptyhome").mkdir()
    r = subprocess.run(["agent-ledger", "setup", "--yes", "-C", str(lead), "--json"], capture_output=True, text=True, env=env)
    out = json.loads(r.stdout)
    assert not out["ok"]
    assert out["actions"][0]["name"] == "email" and out["actions"][0]["status"] == "failed"


def test_github_noreply_address_is_not_shared_looking():
    from agent_ledger.doctor import SHARED_EMAIL
    assert not SHARED_EMAIL.search("12345+alice@users.noreply.github.com")
    assert SHARED_EMAIL.search("noreply@acme.com")
